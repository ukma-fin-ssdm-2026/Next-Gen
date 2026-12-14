"""Moderation Service: адміністративне зняття оголошення (FR-011)."""

import logging
from contextlib import suppress
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from src.domain.exceptions import (
    ListingNotFoundError,
    ListingUnauthorizedError,
    ModerationForbiddenError,
)
from src.domain.favorites import Favorite
from src.domain.listings import Listing, ListingStatus, utc_now
from src.domain.moderation import (
    ModerationAction,
    ModerationActionType,
    normalize_moderation_reason,
)
from src.domain.users import CurrentUser, UserRole
from src.repositories.favorites import FavoriteRepository
from src.repositories.listings import ListingRepository, get_listing_mutation_lock
from src.repositories.moderation import ModerationActionRepository
from src.services.notifications import AlertNotifier

logger = logging.getLogger(__name__)

DEFAULT_APPROVE_REASON = "Схвалено модератором"


class ModerationService:
    """Бізнес-правила модерації незалежно від HTTP-фреймворку."""

    def __init__(
        self,
        listings: ListingRepository,
        favorites: FavoriteRepository,
        actions: ModerationActionRepository,
        notifier: AlertNotifier | None = None,
    ) -> None:
        self._notifier = notifier
        self._listings = listings
        self._favorites = favorites
        self._actions = actions
        # Серіалізує перевірку статусу і зміну стану в межах процесу (in-memory).
        # У PostgreSQL репозиторій створюється на кожен запит, тому між запитами
        # серіалізацію дає рядкове блокування get_for_update (SELECT ... FOR UPDATE).
        self._lock = get_listing_mutation_lock(listings)

    def withdraw_listing(
        self, moderator: CurrentUser | None, listing_id: UUID, reason: str
    ) -> ModerationAction:
        """Знімає активне оголошення з причиною і фіксує дію в журналі.

        Зміна статусу, очищення обраного та запис аудиту виконуються як одна
        операція. У PostgreSQL усі кроки йдуть в одній транзакції сесії запиту
        (`get_db_session`: commit наприкінці, rollback при винятку), а рядок
        оголошення заблоковано через get_for_update. In-memory сховище
        додатково відкочується компенсацією. Фізичного видалення немає (FR-011).
        """
        if moderator is None:
            raise ListingUnauthorizedError("Потрібна ідентифікація користувача")
        if moderator.role != UserRole.ADMIN:
            raise ModerationForbiddenError("Дія дозволена лише адміністраторам")
        action = ModerationAction(
            moderator_id=moderator.user_id,
            listing_id=listing_id,
            action_type=ModerationActionType.WITHDRAW_LISTING,
            reason=normalize_moderation_reason(reason),
        )

        with self._lock:
            return self._withdraw_locked(action, listing_id)

    def _withdraw_locked(
        self, action: ModerationAction, listing_id: UUID
    ) -> ModerationAction:
        """Перевірка статусу і всі зміни стану під одним замком."""
        original = self._listings.get_for_update(listing_id)
        if original is None or not original.is_public():
            raise ListingNotFoundError("Оголошення не знайдено або вже зняте")

        withdrawn = replace(
            original,
            status=ListingStatus.WITHDRAWN,
            updated_at=max(utc_now(), original.updated_at + timedelta(microseconds=1)),
        )
        saved_favorites = self._favorites.list_by_listing(listing_id)
        try:
            self._listings.save(withdrawn)
            self._favorites.delete_by_listing(listing_id)
            self._actions.add(action)
        except Exception:
            # Компенсація потрібна in-memory сховищу. У PostgreSQL сесія після
            # помилки flush може бути вже непридатна — тоді стан відкотить
            # rollback транзакції, а назовні має піти саме початковий виняток.
            with suppress(Exception):
                self._rollback(original, saved_favorites)
            raise
        return action

    def _rollback(self, original: Listing, saved_favorites: list[Favorite]) -> None:
        """Повертає оголошення і записи обраного до стану перед операцією."""
        self._listings.save(original)
        for favorite in saved_favorites:
            if self._favorites.get(favorite.user_id, favorite.listing_id) is None:
                self._favorites.add(favorite)

    # -- черга авто-модерації (FR-023) ---------------------------------------

    def list_pending(
        self, moderator: CurrentUser | None, skip: int = 0, limit: int = 20
    ) -> tuple[list[Listing], int]:
        """Оголошення, затримані авто-модерацією: найстаріші першими, і їх кількість."""
        self._require_admin(moderator)
        return self._listings.list_pending_review(skip, limit)

    def approve_listing(
        self,
        moderator: CurrentUser | None,
        listing_id: UUID,
        reason: str | None = None,
    ) -> ModerationAction:
        """Публікує оголошення з черги й фіксує рішення в журналі."""
        admin = self._require_admin(moderator)
        action = ModerationAction(
            moderator_id=admin.user_id,
            listing_id=listing_id,
            action_type=ModerationActionType.APPROVE_LISTING,
            reason=normalize_moderation_reason(reason or DEFAULT_APPROVE_REASON),
        )
        with self._lock:
            listing = self._decide_locked(
                action, listing_id, ListingStatus.ACTIVE, review_reason=None
            )
        self._notify_seller(
            listing,
            "✅ Ваше оголошення «{title}» схвалено й тепер є в каталозі.",
            f"/listings/{listing_id}",
            "Відкрити оголошення",
        )
        return action

    def reject_listing(
        self, moderator: CurrentUser | None, listing_id: UUID, reason: str
    ) -> ModerationAction:
        """Відхиляє оголошення з черги: REMOVED_BY_MODERATOR, причину бачить автор."""
        admin = self._require_admin(moderator)
        action = ModerationAction(
            moderator_id=admin.user_id,
            listing_id=listing_id,
            action_type=ModerationActionType.REJECT_LISTING,
            reason=normalize_moderation_reason(reason),
        )
        with self._lock:
            listing = self._decide_locked(
                action,
                listing_id,
                ListingStatus.REMOVED_BY_MODERATOR,
                review_reason=action.reason,
            )
        self._notify_seller(
            listing,
            "⛔ Оголошення «{title}» відхилено модератором: " + action.reason,
            "/my",
            "Мої оголошення",
        )
        return action

    def _decide_locked(
        self,
        action: ModerationAction,
        listing_id: UUID,
        new_status: ListingStatus,
        review_reason: str | None,
    ) -> Listing:
        """Переводить PENDING_REVIEW у новий статус разом із записом аудиту."""
        original = self._listings.get_for_update(listing_id)
        if original is None or not original.is_pending_review():
            raise ListingNotFoundError("Оголошення не знайдено або не очікує перевірки")
        decided = replace(
            original,
            status=new_status,
            review_reason=review_reason,
            updated_at=max(utc_now(), original.updated_at + timedelta(microseconds=1)),
        )
        try:
            saved = self._listings.save(decided)
            self._actions.add(action)
        except Exception:
            # Як у withdraw_listing: in-memory відкочуємо вручну, у PostgreSQL це
            # робить rollback транзакції запиту.
            with suppress(Exception):
                self._listings.save(original)
            raise
        return saved

    def _notify_seller(
        self, listing: Listing, template: str, path: str, button: str
    ) -> None:
        """Повідомляє автора про рішення (best-effort, не впливає на результат)."""
        if self._notifier is None:
            return
        try:
            self._notifier.notify_user(
                listing.user_id,
                "listing_decision",
                str(listing.id),
                template.format(title=listing.title),
                path,
                button,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Не вдалося сповістити автора про рішення модератора")

    @staticmethod
    def _require_admin(moderator: CurrentUser | None) -> CurrentUser:
        if moderator is None:
            raise ListingUnauthorizedError("Потрібна ідентифікація користувача")
        if moderator.role != UserRole.ADMIN:
            raise ModerationForbiddenError("Дія дозволена лише адміністраторам")
        return moderator
