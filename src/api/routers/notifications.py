"""Налаштування сповіщень і прив'язка Telegram власного акаунта."""

from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Response, status

from src.api.deps import get_notification_service, require_current_user
from src.api.schemas.listings import ApiValidationErrorResponse, ErrorResponse
from src.api.schemas.notifications import (
    NotificationSettingsResponse,
    NotificationSettingsUpdate,
    TelegramLinkResponse,
    TelegramState,
)
from src.domain.exceptions import ProfileNotFoundError
from src.domain.notifications import ContactRequiredError, TelegramNotConfiguredError
from src.domain.users import CurrentUser, User
from src.services.notifications import NotificationService

router = APIRouter(prefix="/me", tags=["Notifications"])

_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Немає валідної сесії"},
    403: {"model": ErrorResponse, "description": "Обліковий запис заблоковано"},
    404: {"model": ErrorResponse, "description": "Профіль не знайдено"},
    422: {"model": ApiValidationErrorResponse, "description": "Validation Error"},
}


def _state(user: User, service: NotificationService) -> NotificationSettingsResponse:
    return NotificationSettingsResponse(
        email_available=service.email_available,
        email=user.email,
        email_enabled=user.notify_email,
        telegram_enabled=user.notify_telegram,
        telegram=TelegramState(
            available=service.telegram_available,
            bot_username=service.bot_username,
            linked=user.telegram_id is not None,
            username=user.telegram_username,
            contact_hidden=user.telegram_contact_hidden,
        ),
        email_contact_hidden=user.email_contact_hidden,
        phone_contact_hidden=user.phone_contact_hidden,
        location_contact_hidden=user.location_contact_hidden,
    )


def _not_found(exc: ProfileNotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get(
    "/notifications",
    response_model=NotificationSettingsResponse,
    summary="Налаштування сповіщень",
    responses=_RESPONSES,
)
def get_notifications(
    response: Response,
    current_user: CurrentUser = Depends(require_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> NotificationSettingsResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _state(service.get_user(current_user), service)
    except ProfileNotFoundError as exc:
        raise _not_found(exc) from exc


@router.patch(
    "/notifications",
    response_model=NotificationSettingsResponse,
    summary="Змінити налаштування сповіщень",
    description=(
        "Вмикає або вимикає email і Telegram та приховує Telegram у контактах "
        "оголошень. Передані поля змінюються, відсутні лишаються."
    ),
    responses={
        **_RESPONSES,
        409: {"model": ErrorResponse, "description": "Не можна сховати всі контакти"},
    },
)
def update_notifications(
    payload: NotificationSettingsUpdate,
    current_user: CurrentUser = Depends(require_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> NotificationSettingsResponse:
    try:
        user = service.update_preferences(
            current_user,
            notify_email=payload.email_enabled,
            notify_telegram=payload.telegram_enabled,
            telegram_contact_hidden=payload.telegram_contact_hidden,
            email_contact_hidden=payload.email_contact_hidden,
            phone_contact_hidden=payload.phone_contact_hidden,
            location_contact_hidden=payload.location_contact_hidden,
        )
    except ProfileNotFoundError as exc:
        raise _not_found(exc) from exc
    except ContactRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    return _state(user, service)


@router.post(
    "/telegram/link",
    response_model=TelegramLinkResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Отримати посилання на бота для прив'язки Telegram",
    description=(
        "Створює одноразове посилання `t.me/<бот>?start=<токен>`, яке діє 10 "
        "хвилин. Після натискання Start у боті акаунт прив'язується; новий запит "
        "замінює попереднє посилання."
    ),
    responses={
        **_RESPONSES,
        503: {"model": ErrorResponse, "description": "Telegram-бот не налаштовано"},
    },
)
def start_telegram_link(
    response: Response,
    current_user: CurrentUser = Depends(require_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> TelegramLinkResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        url, ttl = service.start_telegram_link(current_user)
    except TelegramNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except ProfileNotFoundError as exc:
        raise _not_found(exc) from exc
    return TelegramLinkResponse(url=url, expires_in_seconds=ttl)


@router.delete(
    "/telegram",
    response_model=NotificationSettingsResponse,
    summary="Відв'язати Telegram",
    responses=_RESPONSES,
)
def unlink_telegram(
    current_user: CurrentUser = Depends(require_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> NotificationSettingsResponse:
    try:
        user = service.unlink_telegram(current_user)
    except ProfileNotFoundError as exc:
        raise _not_found(exc) from exc
    return _state(user, service)


webhook_router = APIRouter(prefix="/telegram", tags=["Notifications"])

WEBHOOK_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


@webhook_router.post(
    "/webhook",
    status_code=status.HTTP_200_OK,
    include_in_schema=False,
)
def telegram_webhook(
    update: dict[str, Any] = Body(...),
    secret: str | None = Header(None, alias=WEBHOOK_SECRET_HEADER),
    service: NotificationService = Depends(get_notification_service),
) -> dict[str, bool]:
    """Приймає оновлення від Telegram; без вірного секрету — 403."""
    if not service.webhook_secret_matches(secret):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    service.handle_bot_update(update)
    return {"ok": True}
