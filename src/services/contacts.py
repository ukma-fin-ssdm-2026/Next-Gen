"""Seller Contact Service: контакт продавця для автентифікованого покупця.

FR-010, SEC-002. Публічні схеми каталогу, деталей і обраного контакт не містять;
єдине місце, де він віддається назовні, — цей сценарій після перевірки сесії.
"""

from dataclasses import dataclass
from uuid import UUID

from src.domain.contact_format import filter_contact
from src.domain.exceptions import ListingNotFoundError, ListingUnauthorizedError
from src.repositories.listings import ListingRepository
from src.repositories.users import UserRepository


@dataclass(frozen=True)
class SellerContact:
    """Контакт продавця конкретного активного оголошення."""

    listing_id: UUID
    contact: str
    telegram: str | None = None
    email: str | None = None


class SellerContactService:
    """Бізнес-правила доступу до контакту незалежно від HTTP-фреймворку."""

    def __init__(
        self, listings: ListingRepository, users: UserRepository | None = None
    ) -> None:
        self._listings = listings
        self._users = users

    def get_contact(self, viewer_id: UUID | None, listing_id: UUID) -> SellerContact:
        """Повертає контакт лише ідентифікованому користувачу й лише для ACTIVE."""
        if viewer_id is None:
            raise ListingUnauthorizedError("Потрібна ідентифікація користувача")
        listing = self._listings.get(listing_id)
        if listing is None or not listing.is_public():
            raise ListingNotFoundError("Оголошення не знайдено")
        telegram = email = None
        contact = listing.contact
        if self._users is not None:
            seller = self._users.get_by_id(listing.user_id)
            if seller is not None:
                telegram = seller.public_telegram_handle()
                email = seller.public_email()
                if viewer_id != listing.user_id:
                    contact = filter_contact(contact, seller)
        return SellerContact(
            listing_id=listing.id,
            contact=contact,
            telegram=telegram,
            email=email,
        )
