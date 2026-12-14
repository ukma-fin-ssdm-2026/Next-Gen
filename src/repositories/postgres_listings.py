"""PostgreSQL-адаптер репозиторію оголошень з транзакційним збереженням зображень."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from src.db.converters import (
    image_domain_to_row,
    listing_domain_to_row,
    listing_row_to_domain,
)
from src.db.models import ListingImageRow, ListingRow
from src.domain.listings import Listing, ListingSortOrder, ListingStatus
from src.repositories.listings import LIVE_STATUSES


class PostgresListingRepository:
    """Реалізує ListingRepository.Protocol.

    Оголошення та пов'язані ListingImage зберігаються в одній транзакції (ADR-002).
    Зняття оголошення з публікації не видаляє його фізично — лише змінює статус.
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self) -> list[Listing]:
        stmt = select(ListingRow).order_by(ListingRow.created_at.desc())
        rows = self._session.execute(stmt).scalars().all()
        return [listing_row_to_domain(r) for r in rows]

    def newest_public_page(self, skip: int, limit: int) -> tuple[list[Listing], int]:
        active = ListingRow.status == ListingStatus.ACTIVE.value
        stmt = (
            select(ListingRow, func.count().over())
            .where(active)
            .order_by(ListingRow.created_at.desc(), ListingRow.listing_id)
            .offset(skip)
            .limit(limit)
        )
        rows = self._session.execute(stmt).all()
        if rows:
            return [listing_row_to_domain(row) for row, _ in rows], rows[0][1]
        total = self._session.scalar(
            select(func.count()).select_from(ListingRow).where(active)
        )
        return [], total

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
        """Каталог з фільтрами, пошуком і сортуванням у SQL (REL-04).

        Семантика збігається з фільтрацією в пам'яті: пошук без урахування
        регістру в назві або описі (спецсимволи `%` і `_` екрануються), ціна
        включно з межами, а за однакової ціни новіші оголошення йдуть першими.
        """
        conditions = [ListingRow.status == ListingStatus.ACTIVE.value]
        if seller_id is not None:
            conditions.append(ListingRow.user_id == seller_id)
        if category_id is not None:
            conditions.append(ListingRow.category_id == category_id)
        needle = query.strip() if query else ""
        if needle:
            conditions.append(
                or_(
                    ListingRow.title.icontains(needle, autoescape=True),
                    ListingRow.description.icontains(needle, autoescape=True),
                )
            )
        if min_price is not None:
            conditions.append(ListingRow.price >= min_price)
        if max_price is not None:
            conditions.append(ListingRow.price <= max_price)

        if sort_order == ListingSortOrder.PRICE_ASC:
            order = [ListingRow.price.asc(), ListingRow.created_at.desc()]
        elif sort_order == ListingSortOrder.PRICE_DESC:
            order = [ListingRow.price.desc(), ListingRow.created_at.desc()]
        elif sort_order == ListingSortOrder.OLDEST:
            order = [ListingRow.created_at.asc()]
        else:
            order = [ListingRow.created_at.desc()]

        stmt = (
            select(ListingRow, func.count().over())
            .where(*conditions)
            .order_by(*order, ListingRow.listing_id)
            .offset(skip)
            .limit(limit)
        )
        rows = self._session.execute(stmt).all()
        if rows:
            return [listing_row_to_domain(row) for row, _ in rows], rows[0][1]
        total = self._session.scalar(
            select(func.count()).select_from(ListingRow).where(*conditions)
        )
        return [], total

    def list_pending_review(self, skip: int, limit: int) -> tuple[list[Listing], int]:
        """Черга авто-модерації: найстаріші першими, із повною кількістю (FR-023)."""
        pending = ListingRow.status == ListingStatus.PENDING_REVIEW.value
        stmt = (
            select(ListingRow, func.count().over())
            .where(pending)
            .order_by(ListingRow.created_at.asc(), ListingRow.listing_id)
            .offset(skip)
            .limit(limit)
        )
        rows = self._session.execute(stmt).all()
        if rows:
            return [listing_row_to_domain(row) for row, _ in rows], rows[0][1]
        total = self._session.scalar(
            select(func.count()).select_from(ListingRow).where(pending)
        )
        return [], total

    def lock_creation(self, owner_id: UUID, fingerprint: str | None) -> None:
        """Транзакційні advisory-блокування за автором і відбитком змісту.

        Без них два паралельні запити (навіть у різних процесах) бачили б однакову
        кількість оголошень і той самий «немає дубліката» до вставки. Ключі беруться
        у стабільному порядку, щоб запити не взаємоблокувалися.
        """
        keys = [f"listing-owner:{owner_id}"]
        if fingerprint:
            keys.append(f"listing-fingerprint:{fingerprint}")
        for key in sorted(keys):
            self._session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": key},
            )

    def count_created_since(self, user_id: UUID, since: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(ListingRow)
            .where(ListingRow.user_id == user_id, ListingRow.created_at >= since)
        )
        return self._session.scalar(stmt) or 0

    def find_duplicate(
        self, fingerprint: str, exclude_id: UUID | None = None
    ) -> Listing | None:
        conditions = [
            ListingRow.content_fingerprint == fingerprint,
            ListingRow.status.in_([status.value for status in LIVE_STATUSES]),
        ]
        if exclude_id is not None:
            conditions.append(ListingRow.listing_id != exclude_id)
        row = (
            self._session.execute(select(ListingRow).where(*conditions).limit(1))
            .scalars()
            .first()
        )
        return listing_row_to_domain(row) if row else None

    def list_by_owner(self, user_id: UUID) -> list[Listing]:
        stmt = (
            select(ListingRow)
            .where(ListingRow.user_id == user_id)
            .order_by(ListingRow.created_at.desc())
        )
        rows = self._session.execute(stmt).scalars().all()
        return [listing_row_to_domain(r) for r in rows]

    def get(self, listing_id: UUID) -> Listing | None:
        row = self._session.get(ListingRow, listing_id)
        return listing_row_to_domain(row) if row else None

    def get_for_update(self, listing_id: UUID) -> Listing | None:
        """SELECT ... FOR UPDATE: рядок заблоковано до commit/rollback сесії.

        Паралельна транзакція, що теж читає цей рядок через get_for_update,
        чекає завершення першої і бачить уже змінений статус (FR-011).
        """
        row = self._session.get(
            ListingRow, listing_id, with_for_update=True, populate_existing=True
        )
        return listing_row_to_domain(row) if row else None

    def add(self, listing: Listing) -> Listing:
        """Зберігає оголошення і його зображення в одній транзакції."""
        row = listing_domain_to_row(listing)
        self._session.add(row)
        self._session.flush()  # отримуємо listing_id для FK

        for img in listing.images:
            img_row = image_domain_to_row(img)
            img_row.listing_id = row.listing_id
            self._session.add(img_row)

        self._session.flush()
        # Перезавантажуємо щоб selectinload зображень спрацював
        self._session.refresh(row)
        return listing_row_to_domain(row)

    def save(self, listing: Listing) -> Listing:
        """Оновлює оголошення та синхронізує зображення в одній транзакції."""
        existing = self._session.get(ListingRow, listing.id)
        if existing is None:
            return self.add(listing)

        row = listing_domain_to_row(listing, existing)

        # Синхронізація зображень
        existing_image_ids = {img.image_id for img in existing.images}
        new_image_ids = {img.image_id for img in listing.images}

        # Видаляємо зображення, яких немає в новому списку
        for img_row in list(existing.images):
            if img_row.image_id not in new_image_ids:
                self._session.delete(img_row)

        # Оновлюємо або додаємо зображення
        for img in listing.images:
            if img.image_id in existing_image_ids:
                existing_img = self._session.get(ListingImageRow, img.image_id)
                if existing_img:
                    image_domain_to_row(img, existing_img)
            else:
                img_row = image_domain_to_row(img)
                img_row.listing_id = row.listing_id
                self._session.add(img_row)

        self._session.flush()
        self._session.refresh(row)
        return listing_row_to_domain(row)

    def delete(self, listing_id: UUID) -> bool:
        """Видаляє оголошення фізично. Для м'якого видалення використовуйте save()."""
        row = self._session.get(ListingRow, listing_id)
        if row is None:
            return False
        self._session.delete(row)
        self._session.flush()
        return True
