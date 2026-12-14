"""Політика авто-модерації: рушій правил плюс перевірки, що потребують сховища (FR-023)."""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from src.config import AutoModerationSettings
from src.domain.auto_moderation import (
    DUPLICATE_FINDING,
    ModerationVerdict,
    content_fingerprint,
    evaluate_text,
    rate_limit_finding,
)
from src.domain.auto_moderation_rules import DEFAULT_ALLOWED_HOSTS
from src.domain.listings import utc_now
from src.repositories.listings import ListingRepository

RATE_WINDOW = timedelta(hours=1)


class AutoModerationPolicy:
    """Вирішує, чи публікувати оголошення одразу, чи затримати для адміністратора.

    Політика нічого не змінює: вона повертає `ModerationVerdict`, а переведення
    у `PENDING_REVIEW` робить `ListingService`.
    """

    def __init__(
        self,
        listings: ListingRepository,
        settings: AutoModerationSettings | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._listings = listings
        self._settings = settings or AutoModerationSettings()
        self._clock = clock

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    def evaluate(
        self,
        title: str,
        description: str,
        owner_id: UUID,
        listing_id: UUID | None = None,
        check_rate: bool = False,
    ) -> ModerationVerdict:
        """Стоп-слова, спам, дублікат і (для нових оголошень) ліміт за годину."""
        if not self._settings.enabled:
            return ModerationVerdict()
        hosts = DEFAULT_ALLOWED_HOSTS + self._settings.allowed_hosts
        verdict = evaluate_text(title, description, hosts)
        extra = []
        fingerprint = content_fingerprint(title, description)
        if fingerprint is not None and self._listings.find_duplicate(
            fingerprint, exclude_id=listing_id
        ):
            extra.append(DUPLICATE_FINDING)
        if check_rate:
            limit = self._settings.max_listings_per_hour
            since = self._clock() - RATE_WINDOW
            if self._listings.count_created_since(owner_id, since) >= limit:
                extra.append(rate_limit_finding(limit))
        return verdict.merged(extra)
