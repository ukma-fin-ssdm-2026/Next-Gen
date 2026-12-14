"""Схеми модерації оголошень, користувачів і категорій (FR-011, FR-013, FR-015)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from src.api.schemas.listings import ListingImageResponse
from src.domain.moderation import (
    MODERATION_REASON_MAX_LENGTH,
    MODERATION_REASON_MIN_LENGTH,
    ModerationActionType,
)

ModerationReason = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=MODERATION_REASON_MIN_LENGTH,
        max_length=MODERATION_REASON_MAX_LENGTH,
    ),
]


class ModerationWithdrawRequest(BaseModel):
    """Тіло запиту містить лише причину; модератор береться із сесії."""

    reason: ModerationReason = Field(
        ...,
        description=(
            "Причина зняття, від "
            f"{MODERATION_REASON_MIN_LENGTH} до {MODERATION_REASON_MAX_LENGTH} "
            "символів після обрізання пробілів"
        ),
        examples=["Оголошення порушує правила: продаж заборонених товарів"],
    )


class ModerationRejectRequest(ModerationWithdrawRequest):
    """Відхилення оголошення з черги авто-модерації; причину побачить автор."""

    reason: ModerationReason = Field(
        ...,
        description=(
            "Причина відхилення, від "
            f"{MODERATION_REASON_MIN_LENGTH} до {MODERATION_REASON_MAX_LENGTH} "
            "символів; її побачить автор оголошення"
        ),
        examples=["Оголошення містить контакт у тексті, вкажіть його в полі контакту"],
    )


class ModerationApproveRequest(BaseModel):
    """Схвалення оголошення з черги; коментар необов'язковий."""

    reason: ModerationReason | None = Field(
        None,
        description="Необов'язковий коментар до схвалення (за замовчуванням стандартний)",
        examples=["Перевірено вручну, збіг хибний"],
    )


class PendingListingResponse(BaseModel):
    """Оголошення в черзі авто-модерації для адміністратора (FR-021)."""

    id: UUID = Field(..., description="Ідентифікатор оголошення")
    title: str = Field(..., description="Назва")
    description: str = Field(..., description="Опис")
    price: float = Field(..., description="Ціна, грн")
    category_id: UUID = Field(..., description="Категорія")
    user_id: UUID = Field(..., description="Автор оголошення")
    review_reason: str | None = Field(
        None, description="Що саме спрацювало в авто-модерації (бачить лише адмін)"
    )
    images: list[ListingImageResponse] = Field(
        default_factory=list, description="Фотографії оголошення"
    )
    created_at: datetime = Field(..., description="Коли подано на публікацію")


class UserModerationRequest(BaseModel):
    """Тіло блокування/розблокування містить лише причину; адмін — із сесії."""

    reason: ModerationReason = Field(
        ...,
        description=(
            "Причина дії, від "
            f"{MODERATION_REASON_MIN_LENGTH} до {MODERATION_REASON_MAX_LENGTH} "
            "символів після обрізання пробілів"
        ),
        examples=["Систематичне розміщення заборонених товарів"],
    )


class UserEmailModerationRequest(UserModerationRequest):
    """Блокування за email: адреса передається в тілі, а не в URL (PII)."""

    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            to_lower=True,
            max_length=254,
            pattern=r"(?i)^[^@\s]+@ukma\.edu\.ua$",
        ),
    ] = Field(
        ...,
        description="Адреса користувача @ukma.edu.ua, який уже входив на сайт",
        examples=["student@ukma.edu.ua"],
    )


class ModerationActionResponse(BaseModel):
    id: UUID = Field(..., description="Ідентифікатор запису модерації")
    listing_id: UUID | None = Field(None, description="Зняте оголошення")
    target_user_id: UUID | None = Field(
        None, description="Заблокований або розблокований користувач"
    )
    suggestion_id: UUID | None = Field(
        None, description="Розглянута пропозиція категорії"
    )
    moderator_id: UUID = Field(..., description="Адміністратор із серверної сесії")
    action_type: ModerationActionType = Field(..., description="Тип дії")
    reason: str = Field(..., description="Зафіксована причина")
    created_at: datetime = Field(..., description="Час виконання дії (UTC)")
