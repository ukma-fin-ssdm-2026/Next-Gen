"""Репозиторій оголошень. Інтерфейс не залежить від FastAPI."""

from datetime import datetime
from threading import RLock
from typing import Protocol, runtime_checkable
from uuid import UUID

from src.domain.auto_moderation import content_fingerprint
from src.domain.listings import (
    Listing,
    ListingSortOrder,
    ListingStatus,
    build_seed_listings,
)

# Статуси, у яких оголошення «живе» і може бути дублікатом (FR-023).
LIVE_STATUSES = (ListingStatus.ACTIVE, ListingStatus.PENDING_REVIEW)


@runtime_checkable
class PagedCatalogueRepository(Protocol):
    def newest_public_page(self, skip: int, limit: int) -> tuple[list[Listing], int]:
        """Повертає сторінку активних оголошень та повну кількість збігів."""
        ...


@runtime_checkable
class FilteredCatalogueRepository(Protocol):
    """Необов'язкова можливість сховища: фільтри, пошук і сортування на боці БД.

    Без неї сервіс завантажує всі оголошення в пам'ять (`list_all`) і фільтрує
    їх у Python (REL-04); реалізація для PostgreSQL повертає лише потрібну
    сторінку.
    """

    def public_page(
        self,
        skip: int,
        limit: int,
        *,
        category_id: UUID | None = None,
        seller_id: UUID | None = None,
        query: str | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        sort_order: ListingSortOrder = ListingSortOrder.NEWEST,
    ) -> tuple[list[Listing], int]:
        """Повертає сторінку активних оголошень та повну кількість збігів."""
        ...


class ListingRepository(Protocol):
    """Контракт сховища оголошень для Listing Service."""

    def list_all(self) -> list[Listing]:
        """Повертає всі оголошення, включно зі знятими з публікації."""

    def list_by_owner(self, user_id: UUID) -> list[Listing]:
        """Повертає всі оголошення вказаного продавця (активні та зняті, FR-005)."""

    def get(self, listing_id: UUID) -> Listing | None:
        """Повертає оголошення за id або None."""

    def get_for_update(self, listing_id: UUID) -> Listing | None:
        """Як get, але блокує запис до кінця поточної транзакції.

        Потрібно для операцій «перевір статус і зміни» (модерація, FR-011),
        щоб паралельна транзакція не побачила застарілий статус.
        """

    def list_pending_review(self, skip: int, limit: int) -> tuple[list[Listing], int]:
        """Оголошення в статусі PENDING_REVIEW, найстаріші першими, і їх кількість."""

    def count_created_since(self, user_id: UUID, since: datetime) -> int:
        """Скільки оголошень (будь-якого статусу) автор створив із моменту `since`."""

    def find_duplicate(
        self, fingerprint: str, exclude_id: UUID | None = None
    ) -> Listing | None:
        """Живе (ACTIVE/PENDING_REVIEW) оголошення з тим самим відбитком змісту."""

    def lock_creation(self, owner_id: UUID, fingerprint: str | None) -> None:
        """Серіалізує перевірку (ліміт, дублікат) і вставку для автора й відбитка.

        PostgreSQL: транзакційні advisory-блокування до кінця транзакції; у пам'яті
        достатньо `get_listing_mutation_lock` у сервісі.
        """

    def add(self, listing: Listing) -> Listing:
        """Зберігає нове оголошення."""

    def save(self, listing: Listing) -> Listing:
        """Оновлює наявне оголошення."""

    def delete(self, listing_id: UUID) -> bool:
        """Видаляє оголошення. True, якщо запис існував."""


class InMemoryListingRepository:
    """Прототипне сховище в пам'яті процесу (до підключення PostgreSQL)."""

    def __init__(self, items: list[Listing] | None = None) -> None:
        self._items: dict[UUID, Listing] = {item.id: item for item in items or []}
        self._mutation_lock = RLock()

    @classmethod
    def with_seed(cls) -> "InMemoryListingRepository":
        """Створює репозиторій із демонстраційними оголошеннями."""
        return cls(build_seed_listings())

    def list_all(self) -> list[Listing]:
        return list(self._items.values())

    def list_by_owner(self, user_id: UUID) -> list[Listing]:
        return [item for item in self._items.values() if item.user_id == user_id]

    def get(self, listing_id: UUID) -> Listing | None:
        return self._items.get(listing_id)

    def get_for_update(self, listing_id: UUID) -> Listing | None:
        # У пам'яті рядкових блокувань немає: серіалізацію забезпечує
        # спільний get_listing_mutation_lock у сервісах.
        return self.get(listing_id)

    def list_pending_review(self, skip: int, limit: int) -> tuple[list[Listing], int]:
        pending = sorted(
            (
                item
                for item in self._items.values()
                if item.status == ListingStatus.PENDING_REVIEW
            ),
            key=lambda item: item.created_at,
        )
        return pending[skip : skip + limit], len(pending)

    def count_created_since(self, user_id: UUID, since: datetime) -> int:
        return sum(
            1
            for item in self._items.values()
            if item.user_id == user_id and item.created_at >= since
        )

    def lock_creation(self, owner_id: UUID, fingerprint: str | None) -> None:
        """У пам'яті серіалізацію забезпечує RLock сервісу."""

    def find_duplicate(
        self, fingerprint: str, exclude_id: UUID | None = None
    ) -> Listing | None:
        for item in self._items.values():
            if item.id == exclude_id or item.status not in LIVE_STATUSES:
                continue
            if content_fingerprint(item.title, item.description) == fingerprint:
                return item
        return None

    def add(self, listing: Listing) -> Listing:
        self._items[listing.id] = listing
        return listing

    def save(self, listing: Listing) -> Listing:
        self._items[listing.id] = listing
        return listing

    def delete(self, listing_id: UUID) -> bool:
        return self._items.pop(listing_id, None) is not None


def get_listing_mutation_lock(repository: ListingRepository) -> RLock:
    """Повертає спільний RLock для серіалізації змін оголошень у межах репозиторію."""
    lock = getattr(repository, "_mutation_lock", None)
    if isinstance(lock, type(RLock())):
        return lock
    new_lock = RLock()
    try:
        setattr(repository, "_mutation_lock", new_lock)
    except Exception:
        return new_lock
    return new_lock
