"""Рушій авто-модерації оголошень (FR-023): чисті функції без БД і HTTP.

Рушій нічого не видаляє й не блокує: він лише повертає `ModerationVerdict`.
Якщо вердикт «підозріле», сервіс переводить оголошення в `PENDING_REVIEW`, і
рішення приймає адміністратор. Перевірки дублікатів і частоти потребують
сховища, тому живуть у `ListingService`, але використовують типи звідси.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from src.domain.auto_moderation_rules import (
    DEFAULT_ALLOWED_HOSTS,
    LATIN_TO_CYRILLIC,
    PHRASE_GAP,
    STOP_RULES,
    StopRule,
)

REVIEW_REASON_MAX_LENGTH = 500
# Серія з ≥5 окремих літер («н а р к о т и к и») склеюється в одне слово.
_SPACED_RUN_MIN = 5
# Текст коротший за цей поріг не перевіряється на дублікати (шум).
_FINGERPRINT_MIN_LENGTH = 20
_CAPS_MIN_LETTERS = 30
_CAPS_RATIO = 0.8

_APOSTROPHES = str.maketrans("", "", "'’ʼ`")
_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_URL = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b(?:t\.me|telegram\.me|wa\.me|instagram\.com|viber\.com)/\S*"
    r"|\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|ua|me|io|xyz|ru|info|app|shop|site|"
    r"online|store|link|cc|top|club)\b(?:/\S*)?",
    re.IGNORECASE,
)
# Довжини обмежені (RFC 5321), а початок можливий лише на межі слова: без цього
# довгий рядок без «@» давав би квадратичний час (Sonar S8786).
_EMAIL = re.compile(
    r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}(?![\w-])"
)
_HANDLE = re.compile(r"(?<![\w@])@[a-z][a-z0-9_]{4,31}\b", re.IGNORECASE)
# Один номер (0XX…, 380XX…, +380XX…) з розділювачами між цифрами; не більше
# 9 цифр після префікса, тож сусідні номери через пробіл не зливаються.
_PHONE = re.compile(r"(?<!\d)\+?(?:380|0)(?:[\s().-]{0,2}\d){9}(?!\d)")
_URL_HOST = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^/?#@]*@)?([^/?#:]*)")
_REPEATED = re.compile(r"(.)\1{7,}")


@dataclass(frozen=True)
class ModerationFinding:
    """Одна причина, чому оголошення затримано."""

    code: str
    label: str
    detail: str = ""

    def text(self) -> str:
        return f"{self.label}: {self.detail}" if self.detail else self.label


@dataclass(frozen=True)
class ModerationVerdict:
    """Результат авто-перевірки: порожній список знахідок означає «чисто»."""

    findings: tuple[ModerationFinding, ...] = ()

    @property
    def flagged(self) -> bool:
        return bool(self.findings)

    def reason_text(self) -> str | None:
        """Текст для адміністратора; обрізається до межі поля БД."""
        if not self.findings:
            return None
        text = "; ".join(item.text() for item in self.findings)
        return text[:REVIEW_REASON_MAX_LENGTH]

    def merged(self, extra: Iterable[ModerationFinding]) -> "ModerationVerdict":
        return ModerationVerdict(self.findings + tuple(extra))


def _fold_token(token: str) -> str:
    """Зводить латиницю-двійник у змішаному за письмом слові до кирилиці."""
    has_cyrillic = any("а" <= ch <= "я" or ch in "іїєґ" for ch in token)
    if not has_cyrillic:
        return token
    return "".join(LATIN_TO_CYRILLIC.get(ch, ch) for ch in token)


def tokenize(text: str) -> list[str]:
    """Нижній регістр, без апострофів, ё→е, склеєні «розрядкою» слова."""
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = normalized.replace("ё", "е").translate(_APOSTROPHES)
    raw = [_fold_token(item) for item in _TOKEN.findall(normalized)]
    tokens: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) >= _SPACED_RUN_MIN:
            tokens.append("".join(run))
        else:
            tokens.extend(run)
        run.clear()

    for item in raw:
        if len(item) == 1:
            run.append(item)
            continue
        flush()
        tokens.append(item)
    flush()
    return tokens


def _element_matches(element: str, token: str) -> bool:
    if element.startswith("="):
        return token == element[1:]
    return token.startswith(element)


def _phrase_at(phrase: tuple[str, ...], tokens: list[str], start: int) -> str | None:
    """Повертає знайдений фрагмент, якщо фраза починається на позиції `start`."""
    if not _element_matches(phrase[0], tokens[start]):
        return None
    matched = [tokens[start]]
    position = start
    for element in phrase[1:]:
        found = None
        limit = min(len(tokens), position + 2 + PHRASE_GAP)
        for index in range(position + 1, limit):
            if _element_matches(element, tokens[index]):
                found = index
                break
        if found is None:
            return None
        matched.append(tokens[found])
        position = found
    return " ".join(matched)


def find_stop_words(
    text: str, rules: tuple[StopRule, ...] = STOP_RULES
) -> list[ModerationFinding]:
    """Знаходить заборонені слова й фрази; по одній знахідці на групу правил."""
    tokens = tokenize(text)
    findings: list[ModerationFinding] = []
    for rule in rules:
        hit = None
        for phrase in rule.phrases:
            for start in range(len(tokens)):
                hit = _phrase_at(phrase, tokens, start)
                if hit:
                    break
            if hit:
                break
        if hit:
            findings.append(
                ModerationFinding(f"stop_word:{rule.code}", rule.label, f"«{hit}»")
            )
    return findings


def _is_allowed_host(match: str, allowed_hosts: tuple[str, ...]) -> bool:
    """Порівнює саме ім'я хоста (а не весь рядок): дозволений домен або піддомен."""
    found = _URL_HOST.match(match.strip().lower())
    hostname = found.group(1).rstrip(".") if found else ""
    if hostname.startswith("www."):
        hostname = hostname[4:]
    return any(
        hostname == host or hostname.endswith(f".{host}") for host in allowed_hosts
    )


def _phone_numbers(text: str) -> list[str]:
    """Телефони у форматах 0XX…, 380XX…, +380XX… з будь-якими розділювачами."""
    return [item.group(0).strip() for item in _PHONE.finditer(text)]


def find_spam(
    text: str, allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
) -> list[ModerationFinding]:
    """Посилання, контакти в тексті, довгі повтори й «крик» великими літерами."""
    findings: list[ModerationFinding] = []
    email_spans = [found.span() for found in _EMAIL.finditer(text)]
    links = [
        found.group(0)
        for found in _URL.finditer(text)
        # Домен усередині адреси email не є посиланням; будь-який інший URL
        # (зокрема з «@» у шляху чи «user@host») перевіряється за хостом.
        if not any(
            start <= found.start() and found.end() <= end for start, end in email_spans
        )
        and not _is_allowed_host(found.group(0), allowed_hosts)
    ]
    if links:
        findings.append(
            ModerationFinding("spam:link", "Спам: зовнішнє посилання", links[0][:60])
        )
    # Контакт у тексті обходить FR-010/SEC-002: анонім побачив би його без входу.
    contacts = _phone_numbers(text) + _EMAIL.findall(text) + _HANDLE.findall(text)
    if contacts:
        findings.append(
            ModerationFinding(
                "spam:contact",
                "Контакт у тексті (має бути в полі контакту)",
                contacts[0][:40],
            )
        )
    if _REPEATED.search(text):
        findings.append(
            ModerationFinding("spam:repeat", "Спам: довгі повтори символів")
        )
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) >= _CAPS_MIN_LETTERS:
        upper = sum(1 for ch in letters if ch.isupper())
        if upper / len(letters) >= _CAPS_RATIO:
            findings.append(
                ModerationFinding("spam:caps", "Спам: текст великими літерами")
            )
    return findings


def comparison_key(text: str) -> str:
    """Текст без регістру, пробілів і розділових знаків (цифри зберігаються)."""
    # Цифри зберігаємо: «iPhone 13 128GB» і «iPhone 14 256GB» — різні товари.
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = folded.replace("ё", "е").translate(_APOSTROPHES)
    return re.sub(r"[\W_]+", "", folded)


def content_fingerprint(title: str, description: str) -> str | None:
    """Відбиток змісту для пошуку дублікатів; None для надто короткого тексту."""
    joined = comparison_key(f"{title} {description}")
    if len(joined) < _FINGERPRINT_MIN_LENGTH:
        return None
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def evaluate_text(
    title: str,
    description: str,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS,
) -> ModerationVerdict:
    """Правила, що працюють лише з текстом (без сховища): стоп-слова й спам."""
    text = f"{title}\n{description}"
    findings = find_stop_words(text) + find_spam(text, allowed_hosts)
    return ModerationVerdict(tuple(findings))


DUPLICATE_FINDING = ModerationFinding(
    "duplicate", "Дублікат: такий самий текст уже є в іншому оголошенні"
)


def rate_limit_finding(limit: int) -> ModerationFinding:
    return ModerationFinding(
        "rate_limit", "Забагато оголошень за годину", f"понад {limit}"
    )


# Повідомлення коротші за цей поріг («Ще актуально?») не вважаються розсилкою:
# їх природно шле кожен покупець різним продавцям.
MASS_MESSAGE_MIN_LENGTH = 40
MASS_MESSAGE_WINDOW_MINUTES = 60


def mass_message_finding(
    body: str,
    conversation_id: UUID,
    recent: list[tuple[UUID, str]],
    threshold: int,
) -> ModerationFinding | None:
    """Один довгий текст у `threshold` і більше різних розмов — «розсилка».

    `recent` — пари (розмова, текст) недавніх повідомлень цього відправника,
    разом із поточним.
    """
    key = comparison_key(body)
    if len(key) < MASS_MESSAGE_MIN_LENGTH:
        return None
    conversations = {conversation_id}
    conversations.update(
        other_id for other_id, other_body in recent if comparison_key(other_body) == key
    )
    if len(conversations) < threshold:
        return None
    return ModerationFinding(
        "chat:mass",
        "Масова розсилка",
        f"той самий текст у {len(conversations)} розмовах за годину",
    )


def evaluate_chat_message(body: str) -> ModerationVerdict:
    """Правила для особистих повідомлень: стоп-слова й шахрайські фрази."""
    return ModerationVerdict(tuple(find_stop_words(body)))
