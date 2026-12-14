"""Тести рушія й політики авто-модерації оголошень (FR-023)."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from src.config import AutoModerationSettings, ConfigurationError
from src.domain.auto_moderation import (
    content_fingerprint,
    evaluate_text,
    find_spam,
    find_stop_words,
    tokenize,
)
from src.domain.listings import Listing, ListingStatus, SEED_CATEGORY_ID
from src.repositories.listings import InMemoryListingRepository
from src.services.auto_moderation import AutoModerationPolicy

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def codes(title: str, description: str = "") -> list[str]:
    return [item.code for item in evaluate_text(title, description).findings]


# -- стоп-слова ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "description", "code"),
    [
        ("Продам пістолет", "майже новий", "stop_word:weapons"),
        ("Куплю зброю", "", "stop_word:weapons"),
        ("Продам марихуану", "", "stop_word:drugs"),
        ("Горілка, коньяк", "", "stop_word:alcohol_tobacco"),
        ("Вейп з рідиною", "", "stop_word:alcohol_tobacco"),
        ("Продам vape", "", "stop_word:alcohol_tobacco"),
        ("Курсові роботи на замовлення", "", "stop_word:academic_fraud"),
        ("Допоможу", "пишу курсові та реферати", "stop_word:academic_fraud"),
        ("Робота", "потрібна передоплата на картку", "stop_word:scam"),
        ("Швидкий заробіток без вкладень", "", "stop_word:scam"),
    ],
)
def test_stop_words_flag_prohibited_items(title: str, description: str, code: str):
    """[FR-023] Заборонені товари й фрази потрапляють у чергу з правильним кодом."""
    assert code in codes(title, description)


@pytest.mark.parametrize(
    "title",
    [
        "Пральний автомат",
        "Ніж кухонний",
        "Кружка для пива",
        "Алкотестер",
        "Закладка для книжки",
        "Гранатовий браслет",
        "Патрон для лампи",
        "Конспект з алгебри",
        "Чайник електричний",
    ],
)
def test_ordinary_student_items_are_not_flagged(title: str):
    """[FR-023] Типові студентські речі не дають хибних спрацювань."""
    assert codes(title, "Стан добрий, віддам зі знижкою.") == []


def test_latin_lookalikes_do_not_bypass_stop_words():
    """[FR-023] Латинська «i» у слові «пiстолет» не обходить перевірку."""
    assert "stop_word:weapons" in codes("Продам пiстолет")


def test_spaced_out_letters_are_joined():
    """[FR-023] «н а р к о т и к и» склеюється й ловиться."""
    assert "stop_word:drugs" in codes("н а р к о т и к и")
    assert "stop_word:drugs" in codes("н.а.р.к.о.т.и.к.и")


def test_short_spaced_runs_are_not_joined():
    """[FR-023] Звичайні однолітерні слова («я в з і») не склеюються в слова."""
    assert tokenize("я в з і") == ["я", "в", "з", "і"]


def test_stop_phrase_needs_both_parts_in_order():
    """[FR-023] «курсові» без «замовлення» не підозрілі (конспект курсу)."""
    assert find_stop_words("Конспект курсової з економіки") == []


def test_stop_finding_names_the_matched_text():
    """[FR-023] Адмін бачить, що саме спрацювало."""
    [finding] = find_stop_words("Продам пістолет")
    assert finding.label == "Зброя й вибухівка"
    assert "пістолет" in finding.detail


# -- спам і контакти -------------------------------------------------------------


@pytest.mark.parametrize(
    "description",
    ["телефонуйте 0501234567", "+380 (50) 123-45-67", "пишіть 050 123 45 67"],
)
def test_phone_in_text_is_flagged(description: str):
    """[FR-023] [FR-010] Телефон в описі обійшов би приховування контакту."""
    assert "spam:contact" in codes("Книга", description)


def test_email_and_handle_in_text_are_flagged():
    """[FR-023] [FR-010] Email і @-нік в описі теж вважаються контактом у тексті."""
    assert "spam:contact" in codes("Книга", "пишіть student@ukma.edu.ua")
    assert "spam:contact" in codes("Книга", "мій тг @student_ukma")


def test_price_and_isbn_numbers_are_not_phones():
    """[FR-023] Ціни й довгі числа, що не схожі на телефон, не спрацьовують."""
    assert codes("Чайник", "Ціна 1 234 999 грн, артикул 12345678") == []


def test_external_link_is_flagged_but_own_site_is_allowed():
    """[FR-023] Зовнішнє посилання спам, посилання на власний сайт ні."""
    assert "spam:link" in codes("Ноутбук", "детальніше https://olx.ua/abc")
    assert "spam:link" in codes("Ноутбук", "канал t.me/shop")
    assert codes("Ноутбук", "див. baraholka-naukma.app/listings/1") == []


def test_repeated_characters_and_caps_are_flagged():
    """[FR-023] Довгі повтори й текст великими літерами підозрілі."""
    assert "spam:repeat" in codes("ААААААААААААА", "")
    shout = "ТЕРМІНОВО ПРОДАМ ВСЕ ЗА НИЗЬКОЮ ЦІНОЮ ШВИДКО ЗАБЕРІТЬ"
    assert "spam:caps" in [item.code for item in find_spam(shout)]


def test_short_all_caps_title_is_not_flagged():
    """[FR-023] «ПРОДАМ НОУТБУК» у назві без довгого тексту не вважається криком."""
    assert codes("ПРОДАМ НОУТБУК", "Стан ідеальний.") == []


def test_clean_text_has_no_findings_and_no_reason():
    """[FR-023] Чистий текст: вердикт не підозрілий, причини немає."""
    verdict = evaluate_text("Конспект з алгебри", "Друкований, майже новий.")
    assert not verdict.flagged
    assert verdict.reason_text() is None


def test_reason_text_is_truncated_to_column_limit():
    """[FR-023] Причина не перевищує межу поля БД (500)."""
    verdict = evaluate_text("пістолет " * 400, "")
    assert len(verdict.reason_text() or "") <= 500


# -- відбиток змісту ------------------------------------------------------------


def test_fingerprint_ignores_case_spacing_and_punctuation():
    """[FR-023] Відбиток не залежить від регістру, пробілів і розділових знаків."""
    first = content_fingerprint(
        "Продам ноутбук Lenovo", "Стан ідеальний, батарея тримає"
    )
    second = content_fingerprint(
        "ПРОДАМ  ноутбук lenovo!!", "стан ідеальний... батарея тримає"
    )
    assert first is not None and first == second


def test_fingerprint_skips_very_short_text():
    """[FR-023] Дуже короткий текст не перевіряється на дублікати (шум)."""
    assert content_fingerprint("Книга", "ок") is None


# -- політика (потребує сховища) ------------------------------------------------


def make_listing(
    owner,
    title="Ноутбук Lenovo",
    description="Стан ідеальний, батарея тримає",
    **fields,
):
    return Listing(
        title=title,
        description=description,
        price=100.0,
        category_id=SEED_CATEGORY_ID,
        contact="@someone",
        user_id=owner,
        created_at=fields.pop("created_at", NOW),
        **fields,
    )


def policy_for(repository, **settings) -> AutoModerationPolicy:
    return AutoModerationPolicy(
        repository, AutoModerationSettings(**settings), clock=lambda: NOW
    )


def test_policy_flags_duplicate_of_live_listing():
    """[FR-023] Той самий текст в іншому живому оголошенні дає «дублікат»."""
    repository = InMemoryListingRepository([make_listing(uuid4())])
    verdict = policy_for(repository).evaluate(
        "Ноутбук Lenovo", "Стан ідеальний, батарея тримає", uuid4()
    )
    assert [item.code for item in verdict.findings] == ["duplicate"]


def test_policy_ignores_duplicate_of_withdrawn_listing():
    """[FR-023] Знятий дублікат не заважає повторно виставити товар."""
    repository = InMemoryListingRepository(
        [make_listing(uuid4(), status=ListingStatus.WITHDRAWN)]
    )
    verdict = policy_for(repository).evaluate(
        "Ноутбук Lenovo", "Стан ідеальний, батарея тримає", uuid4()
    )
    assert not verdict.flagged


def test_policy_does_not_match_listing_with_itself():
    """[FR-023] Під час редагування оголошення не вважається дублікатом самого себе."""
    own = make_listing(uuid4())
    verdict = policy_for(InMemoryListingRepository([own])).evaluate(
        own.title, own.description, own.user_id, listing_id=own.id
    )
    assert not verdict.flagged


def test_policy_rate_limit_counts_last_hour_only():
    """[FR-023] Понад ліміт за годину дає знахідку; старі оголошення не рахуються."""
    owner = uuid4()
    recent = [
        make_listing(
            owner, title=f"Річ {i}", description=f"Унікальний опис номер {i} " * 3
        )
        for i in range(3)
    ]
    old = make_listing(
        owner,
        title="Стара річ",
        description="Дуже давно виставлена річ " * 3,
        created_at=NOW - timedelta(hours=3),
    )
    repository = InMemoryListingRepository([*recent, old])
    flagged = policy_for(repository, max_listings_per_hour=3).evaluate(
        "Нова річ", "Зовсім інший опис товару " * 2, owner, check_rate=True
    )
    assert [item.code for item in flagged.findings] == ["rate_limit"]
    allowed = policy_for(repository, max_listings_per_hour=4).evaluate(
        "Нова річ", "Зовсім інший опис товару " * 2, owner, check_rate=True
    )
    assert not allowed.flagged


def test_policy_rate_limit_is_skipped_for_edits():
    """[FR-023] Ліміт за годину застосовується лише до нових оголошень."""
    owner = uuid4()
    repository = InMemoryListingRepository(
        [
            make_listing(owner, title=f"Річ {i}", description=f"Опис номер {i} " * 4)
            for i in range(5)
        ]
    )
    verdict = policy_for(repository, max_listings_per_hour=1).evaluate(
        "Річ 1", "Новий опис товару " * 3, owner
    )
    assert not verdict.flagged


def test_disabled_policy_never_flags():
    """[FR-023] AUTO_MODERATION_ENABLED=false повертає стару поведінку."""
    verdict = policy_for(InMemoryListingRepository(), enabled=False).evaluate(
        "Продам пістолет", "https://olx.ua/x 0501234567", uuid4(), check_rate=True
    )
    assert not verdict.flagged


# -- налаштування -----------------------------------------------------------------


def test_settings_defaults_and_frontend_host(monkeypatch):
    """[FR-023] За замовчуванням увімкнено; хост FRONTEND_URL не вважається спамом."""
    monkeypatch.delenv("AUTO_MODERATION_ENABLED", raising=False)
    monkeypatch.delenv("AUTO_MODERATION_MAX_LISTINGS_PER_HOUR", raising=False)
    monkeypatch.setenv("FRONTEND_URL", "https://shop.example.org/")
    settings = AutoModerationSettings.from_env()
    assert settings.enabled is True
    assert settings.max_listings_per_hour == 10
    assert settings.allowed_hosts == ("shop.example.org",)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTO_MODERATION_ENABLED", "maybe"),
        ("AUTO_MODERATION_MAX_LISTINGS_PER_HOUR", "many"),
        ("AUTO_MODERATION_MAX_LISTINGS_PER_HOUR", "0"),
    ],
)
def test_settings_reject_invalid_values(monkeypatch, name: str, value: str):
    """[FR-023] Некоректні значення змінних — помилка конфігурації, а не мовчки."""
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError):
        AutoModerationSettings.from_env()


def test_settings_can_disable(monkeypatch):
    """[FR-023] Аварійний вимикач працює."""
    monkeypatch.setenv("AUTO_MODERATION_ENABLED", "false")
    assert AutoModerationSettings.from_env().enabled is False


def test_allowlist_matches_hostname_not_substring():
    """[TP-059] [FR-023] Чужий домен зі «вшитою» назвою нашого не проходить."""
    for link in (
        "https://baraholka-naukma.app.evil.com/x",
        "https://evil.example/baraholka-naukma.app",
        "evil-baraholka-naukma.app/promo",
    ):
        assert "spam:link" in codes("Ноутбук", f"детальніше {link}"), link


def test_allowlist_accepts_own_domain_subdomain_and_port():
    """[TP-059] [FR-023] Власний домен, його піддомен і www не вважаються спамом."""
    for link in (
        "https://baraholka-naukma.app/listings/1",
        "https://www.baraholka-naukma.app/",
        "https://m.baraholka-naukma.app/x",
        "http://baraholka-naukma.app:8080/x",
    ):
        assert codes("Ноутбук", f"див. {link}") == [], link


def test_adjacent_phone_numbers_are_both_detected():
    """[TP-059] [FR-023] [SEC-002] Два номери через пробіл не зливаються в один."""
    assert "spam:contact" in codes("Книга", "0501234567 0671234567")
    from src.domain.auto_moderation import _phone_numbers

    assert len(_phone_numbers("0501234567 0671234567")) == 2


def test_fingerprint_keeps_numbers_so_variants_are_not_duplicates():
    """[TP-059] [FR-023] Моделі й обсяги, що відрізняються цифрами, не дублікати."""
    description = "Стан ідеальний, повний комплект, гарантія магазину."
    first = content_fingerprint("iPhone 13 128GB", description)
    second = content_fingerprint("iPhone 14 256GB", description)
    assert first is not None and second is not None and first != second


def test_userinfo_trick_in_link_is_still_held():
    """[TP-059] [FR-023] «домен@чужий-хост» не проходить (вважається контактом)."""
    found = codes("Ноутбук", "https://baraholka-naukma.app@evil.com/")
    assert "spam:link" in found


def test_url_with_at_sign_in_path_is_flagged_as_link():
    """[TP-059] [FR-023] «@» у шляху посилання не робить його винятком."""
    assert "spam:link" in codes("Ноутбук", "https://evil.example/@1")


def test_email_domain_alone_is_not_reported_as_link():
    """[TP-059] [FR-023] Домен в адресі email дає лише «контакт», а не «посилання»."""
    assert codes("Книга", "пишіть student@ukma.edu.ua") == ["spam:contact"]
