"""Залежності FastAPI: збирає сервіси на краю застосунку.

PostgreSQL-адаптери підключаються через DATABASE_URL (ADR-002).
Якщо DATABASE_URL не задано, використовується in-memory fallback
(лише для локальної розробки без Docker).
"""

import os
from collections.abc import Callable
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from src.config import (
    AutoModerationSettings,
    ConfigurationError,
    EntraSettings,
    NotificationSettings,
    get_admin_emails,
    get_image_storage_dir,
    get_review_min_count_to_display,
)
from src.domain.conversations import ChatSettings
from src.domain.listings import Listing
from src.domain.users import CurrentUser
from src.integrations.entra import EntraOidcClient, MsalEntraOidcClient
from src.integrations.dev_channels import DevEmailSender, DevTelegramSender
from src.integrations.mailer import SmtpSender
from src.integrations.telegram import TelegramSender
from src.repositories.categories import InMemoryCategoryRepository
from src.repositories.conversations import InMemoryConversationRepository
from src.repositories.category_suggestions import (
    InMemoryCategorySuggestionRepository,
)
from src.repositories.favorites import InMemoryFavoriteRepository
from src.repositories.image_storage import ImageStorage, LocalImageStorage
from src.repositories.listings import InMemoryListingRepository
from src.repositories.moderation import InMemoryModerationActionRepository
from src.repositories.notification_throttle import InMemoryNotificationThrottle
from src.repositories.telegram_links import InMemoryTelegramLinkRepository
from src.repositories.users import InMemoryUserRepository
from src.services.auth import (
    AuthService,
    BlockedUserError,
    EntraAuthConfig,
    InvalidSessionError,
)
from src.repositories.seller_reviews import (
    InMemorySellerReviewRepository,
    SellerReviewRepository,
)
from src.repositories.message_reports import InMemoryMessageReportRepository
from src.repositories.support import (
    InMemoryActivityRepository,
    InMemoryComplaintRepository,
    InMemoryFeedbackRepository,
)
from src.services.activity import ActivityLogService
from src.repositories.postgres_auth_sessions import (
    NOTICE_KIND,
    PostgresAuthSessionStore,
    PostgresOidcFlowStore,
)
from src.services.auth_sessions import (
    AuthSessionStore,
    InMemoryAuthSessionStore,
    InMemoryOidcFlowStore,
    OidcFlowStore,
)
from src.services.categories import CategoryService
from src.services.category_suggestions import CategorySuggestionService
from src.services.complaints import ComplaintService
from src.services.contacts import SellerContactService
from src.services.conversations import ConversationService
from src.services.favorites import FavoriteService
from src.services.feedback import FeedbackService
from src.services.listings import ListingService
from src.services.chat_screening import ChatScreeningService
from src.services.message_reports import MessageReportService
from src.services.moderation import ModerationService
from src.services.auto_moderation import AutoModerationPolicy
from src.services.notifications import AlertNotifier, NotificationService
from src.services.profile import ProfileService
from src.services.seller_reviews import SellerReviewService
from src.services.user_moderation import UserModerationService

# ---------------------------------------------------------------------------
# Визначаємо, чи доступний PostgreSQL
# ---------------------------------------------------------------------------

_USE_POSTGRES = bool(os.getenv("DATABASE_URL", "").strip())

# ---------------------------------------------------------------------------
# Singleton репозиторії (in-memory fallback для розробки без Docker)
# ---------------------------------------------------------------------------

image_storage: ImageStorage = LocalImageStorage(get_image_storage_dir())
oidc_flow_store = InMemoryOidcFlowStore()
auth_session_store = InMemoryAuthSessionStore()
# Короткоживучі «квитки» для показу заблокованому користувачеві причини (FR-013).
BLOCKED_NOTICE_COOKIE_NAME = "baraholka_blocked_notice"
BLOCKED_NOTICE_TTL_SECONDS = 10 * 60
blocked_notice_store = InMemoryAuthSessionStore(ttl_seconds=BLOCKED_NOTICE_TTL_SECONDS)

# In-memory singletons (використовуються якщо немає DATABASE_URL)
_inmem_category_repository = InMemoryCategoryRepository.with_seed()
_inmem_category_suggestion_repository = InMemoryCategorySuggestionRepository()
_inmem_listing_repository = InMemoryListingRepository.with_seed()
_inmem_favorite_repository = InMemoryFavoriteRepository()
_inmem_moderation_action_repository = InMemoryModerationActionRepository()
_inmem_user_repository = InMemoryUserRepository()
_inmem_complaint_repository = InMemoryComplaintRepository()
_inmem_message_report_repository = InMemoryMessageReportRepository()
_inmem_feedback_repository = InMemoryFeedbackRepository()
_inmem_activity_repository = InMemoryActivityRepository()
_inmem_conversation_repository = InMemoryConversationRepository()
_inmem_notification_throttle = InMemoryNotificationThrottle()
_inmem_telegram_links = InMemoryTelegramLinkRepository()
_inmem_seller_reviews = InMemorySellerReviewRepository()

SESSION_COOKIE_NAME = "baraholka_session"
OIDC_STATE_COOKIE_NAME = "baraholka_oidc_state"


# ---------------------------------------------------------------------------
# FastAPI залежність: сесія БД (PostgreSQL або None для in-memory)
# ---------------------------------------------------------------------------


def get_db_session():
    """FastAPI залежність: повертає SQLAlchemy Session або None."""
    if not _USE_POSTGRES:
        yield None
        return
    from src.db.engine import get_db_session as _get_session

    yield from _get_session()


DbSession = Annotated[Session | None, Depends(get_db_session)]


def _probe_postgres() -> str:
    """Виконує мінімальний запит до PostgreSQL для readiness-перевірки."""
    from sqlalchemy import text

    from src.db.engine import get_engine

    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1")).scalar_one()
    return "ok"


def get_database_readiness_probe() -> Callable[[], str]:
    """Повертає probe активного сховища даних.

    In-memory fallback не має зовнішньої залежності, тому готовий одразу.
    У production з ``DATABASE_URL`` probe виконує реальний ``SELECT 1``.
    """
    if not _USE_POSTGRES:
        return lambda: "in-memory"
    return _probe_postgres


# ---------------------------------------------------------------------------
# Repository factories (вибирають PostgreSQL або in-memory залежно від конфігурації)
# ---------------------------------------------------------------------------


def get_user_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій користувачів."""
    if session is not None:
        from src.repositories.postgres_users import PostgresUserRepository

        return PostgresUserRepository(session)
    return _inmem_user_repository


def get_category_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій категорій."""
    if session is not None:
        from src.repositories.postgres_categories import PostgresCategoryRepository

        return PostgresCategoryRepository(session)
    return _inmem_category_repository


def get_category_suggestion_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій пропозицій категорій."""
    if session is not None:
        from src.repositories.postgres_category_suggestions import (
            PostgresCategorySuggestionRepository,
        )

        return PostgresCategorySuggestionRepository(session)
    return _inmem_category_suggestion_repository


def get_listing_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій оголошень."""
    if session is not None:
        from src.repositories.postgres_listings import PostgresListingRepository

        return PostgresListingRepository(session)
    return _inmem_listing_repository


def get_favorite_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій обраного."""
    if session is not None:
        from src.repositories.postgres_favorites_moderation import (
            PostgresFavoriteRepository,
        )

        return PostgresFavoriteRepository(session)
    return _inmem_favorite_repository


def get_moderation_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій дій модерації."""
    if session is not None:
        from src.repositories.postgres_favorites_moderation import (
            PostgresModerationActionRepository,
        )

        return PostgresModerationActionRepository(session)
    return _inmem_moderation_action_repository


# ---------------------------------------------------------------------------
# Service factories
# ---------------------------------------------------------------------------


def get_image_storage() -> ImageStorage:
    """Повертає сховище зображень для ін'єкції в роутери."""
    return image_storage


def get_category_service(
    session: DbSession = None,
) -> CategoryService:
    """Повертає Category Service для ін'єкції в роутери."""
    return CategoryService(get_category_repository(session))


def get_category_suggestion_service(
    session: DbSession = None,
) -> CategorySuggestionService:
    """Повертає Category Suggestion Service для ін'єкції в роутери (FR-015)."""
    cat_repo = get_category_repository(session)
    cat_service = CategoryService(cat_repo)
    return CategorySuggestionService(
        suggestions=get_category_suggestion_repository(session),
        categories=cat_repo,
        category_service=cat_service,
        listings=get_listing_repository(session),
        actions=get_moderation_repository(session),
    )


def get_listing_service(
    session: DbSession = None,
) -> ListingService:
    """Повертає Listing Service для ін'єкції в роутери."""
    cat_repo = get_category_repository(session)
    cat_service = CategoryService(cat_repo)
    cat_suggestion_service = CategorySuggestionService(
        suggestions=get_category_suggestion_repository(session),
        categories=cat_repo,
        category_service=cat_service,
        listings=get_listing_repository(session),
        actions=get_moderation_repository(session),
    )
    listings = get_listing_repository(session)
    notifier = get_notification_service(session)
    return ListingService(
        listings,
        image_storage=image_storage,
        favorites=get_favorite_repository(session),
        category_validator=cat_service.is_valid_category_id,
        category_suggestion_service=cat_suggestion_service,
        auto_moderation=AutoModerationPolicy(
            listings, AutoModerationSettings.from_env()
        ),
        on_held_for_review=_held_listing_alert(listings, notifier),
    )


def _held_listing_alert(listings, notifier: AlertNotifier) -> Callable[[Listing], None]:
    """Сповіщення адміністраторам: оголошення затримано авто-модерацією (FR-023)."""

    def alert(listing: Listing) -> None:
        _, queued = listings.list_pending_review(0, 1)
        notifier.notify_admins(
            "listing_review",
            f"🕵️ Оголошення «{listing.title}» чекає перевірки: "
            f"{listing.review_reason}. У черзі: {queued}.",
            "/admin/review",
            "Відкрити чергу перевірки",
        )

    return alert


def get_favorite_service(
    session: DbSession = None,
) -> FavoriteService:
    """Повертає Favorite Service, що ділить сховища з Listing Service."""
    return FavoriteService(
        get_favorite_repository(session), get_listing_repository(session)
    )


def get_contact_service(
    session: DbSession = None,
) -> SellerContactService:
    """Повертає Seller Contact Service, що читає те саме сховище оголошень."""
    return SellerContactService(
        get_listing_repository(session), get_user_repository(session)
    )


def get_moderation_service(
    session: DbSession = None,
) -> ModerationService:
    """Повертає Moderation Service зі спільними сховищами оголошень і обраного."""
    return ModerationService(
        get_listing_repository(session),
        get_favorite_repository(session),
        get_moderation_repository(session),
        notifier=get_notification_service(session),
    )


def get_entra_settings() -> EntraSettings:
    try:
        return EntraSettings.from_env()
    except ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Microsoft Entra ID ще не сконфігуровано",
        ) from exc


def get_auth_service(
    settings: EntraSettings = Depends(get_entra_settings),
    session: DbSession = None,
) -> AuthService:
    try:
        admin_emails = get_admin_emails()
    except ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Список адміністраторів налаштовано некоректно",
        ) from exc
    return AuthService(
        get_user_repository(session),
        EntraAuthConfig(
            tenant_id=settings.tenant_id,
            issuer=settings.issuer,
            audience=settings.client_id,
        ),
        admin_emails,
    )


def get_user_moderation_service(
    session: DbSession = None,
) -> UserModerationService:
    """Повертає User Moderation Service для ін'єкції в роутери (FR-013)."""
    return UserModerationService(
        get_user_repository(session),
        get_moderation_repository(session),
        get_auth_session_store(session),
    )


def get_message_report_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory сховище скарг на повідомлення."""
    if session is not None:
        from src.repositories.message_reports import PostgresMessageReportRepository

        return PostgresMessageReportRepository(session)
    return _inmem_message_report_repository


def get_complaint_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій скарг."""
    if session is not None:
        from src.repositories.postgres_support import PostgresComplaintRepository

        return PostgresComplaintRepository(session)
    return _inmem_complaint_repository


def get_feedback_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory репозиторій звернень."""
    if session is not None:
        from src.repositories.postgres_support import PostgresFeedbackRepository

        return PostgresFeedbackRepository(session)
    return _inmem_feedback_repository


def get_activity_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory журнал дій."""
    if session is not None:
        from src.repositories.postgres_support import PostgresActivityRepository

        return PostgresActivityRepository(session)
    return _inmem_activity_repository


def get_seller_review_service(session: DbSession = None) -> SellerReviewService:
    """Збирає сховище оцінок і журнал у межах однієї сесії запиту."""
    reviews: SellerReviewRepository = _inmem_seller_reviews
    if session is not None:
        from src.repositories.postgres_seller_reviews import (
            PostgresSellerReviewRepository,
        )

        reviews = PostgresSellerReviewRepository(session)
    return SellerReviewService(
        reviews,
        get_user_repository(session),
        get_listing_repository(session),
        get_activity_repository(session),
        get_review_min_count_to_display(),
    )


def get_activity_service(session: DbSession = None) -> ActivityLogService:
    """Повертає сервіс журналу дій для ін'єкції в роутери (FR-018)."""
    return ActivityLogService(
        get_activity_repository(session),
        get_user_repository(session),
        get_moderation_repository(session),
    )


def get_conversation_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory сховище розмов (ADR-005)."""
    if session is not None:
        from src.repositories.postgres_conversations import (
            PostgresConversationRepository,
        )

        return PostgresConversationRepository(session)
    return _inmem_conversation_repository


def get_notification_throttle(session: DbSession = None):
    """Повертає PostgreSQL або in-memory ліміт частоти сповіщень."""
    if session is not None:
        from src.repositories.postgres_notification_throttle import (
            PostgresNotificationThrottle,
        )

        return PostgresNotificationThrottle(session)
    return _inmem_notification_throttle


def get_telegram_link_repository(session: DbSession = None):
    """Повертає PostgreSQL або in-memory сховище токенів прив'язки Telegram."""
    if session is not None:
        from src.repositories.postgres_telegram_links import (
            PostgresTelegramLinkRepository,
        )

        return PostgresTelegramLinkRepository(session)
    return _inmem_telegram_links


def _email_channel(settings: NotificationSettings):
    if settings.dev_fake:
        return DevEmailSender()
    return SmtpSender(settings) if settings.email_enabled else None


def _telegram_channel(settings: NotificationSettings):
    if settings.dev_fake:
        return DevTelegramSender()
    if settings.telegram_enabled:
        return TelegramSender(settings.telegram_bot_token)
    return None


def get_notification_service(session: DbSession = None) -> NotificationService:
    """Повертає сервіс сповіщень; канали вмикаються змінними `SMTP_*`/`TELEGRAM_*`."""
    settings = NotificationSettings.from_env()
    conversations = get_conversation_repository(session)
    return NotificationService(
        get_user_repository(session),
        get_notification_throttle(session),
        get_telegram_link_repository(session),
        settings,
        email=_email_channel(settings),
        telegram=_telegram_channel(settings),
        unread_counter=conversations.total_unread,
    )


def get_conversation_service(session: DbSession = None) -> ConversationService:
    """Повертає сервіс чату; ліміти й строк зберігання читаються з `CHAT_*`."""
    conversations = get_conversation_repository(session)
    screening = ChatScreeningService(
        conversations,
        get_message_report_repository(session),
        AutoModerationSettings.from_env(),
        notifier=get_notification_service(session),
    )
    return ConversationService(
        conversations,
        get_listing_repository(session),
        get_user_repository(session),
        get_activity_service(session),
        ChatSettings.from_env(),
        notifier=get_notification_service(session),
        screener=screening.screen,
    )


def get_message_report_service(session: DbSession = None) -> MessageReportService:
    """Повертає сервіс скарг на повідомлення чату."""
    return MessageReportService(
        get_message_report_repository(session),
        get_conversation_repository(session),
        get_user_repository(session),
        notifier=get_notification_service(session),
    )


def get_complaint_service(session: DbSession = None) -> ComplaintService:
    """Повертає сервіс скарг на оголошення (FR-016)."""
    return ComplaintService(
        get_complaint_repository(session),
        get_listing_repository(session),
        get_user_repository(session),
        get_activity_service(session),
        notifier=get_notification_service(session),
    )


def get_feedback_service(session: DbSession = None) -> FeedbackService:
    """Повертає сервіс звернень до адміністрації (FR-017)."""
    return FeedbackService(
        get_feedback_repository(session),
        get_user_repository(session),
        get_activity_service(session),
    )


def get_profile_service(
    session: DbSession = None,
) -> ProfileService:
    """Повертає Profile Service для ін'єкції в роутери (FR-014)."""
    return ProfileService(get_user_repository(session), image_storage)


def get_entra_oidc_client(
    settings: EntraSettings = Depends(get_entra_settings),
) -> EntraOidcClient:
    return MsalEntraOidcClient(settings)


def get_oidc_flow_store(session: DbSession = None) -> OidcFlowStore:
    """PostgreSQL-стан спільний для воркерів; без БД — пам'ять процесу."""
    if session is not None:
        return PostgresOidcFlowStore(session)
    return oidc_flow_store


def get_auth_session_store(session: DbSession = None) -> AuthSessionStore:
    if session is not None:
        return PostgresAuthSessionStore(session)
    return auth_session_store


def get_blocked_notice_store(session: DbSession = None) -> AuthSessionStore:
    if session is not None:
        return PostgresAuthSessionStore(
            session, ttl_seconds=BLOCKED_NOTICE_TTL_SECONDS, kind=NOTICE_KIND
        )
    return blocked_notice_store


SessionCookie = Annotated[
    str | None,
    Cookie(alias=SESSION_COOKIE_NAME, description="Непрозорий ID серверної сесії"),
]


def _resolve_auth_service(request: Request, session: Session | None) -> AuthService:
    """Build auth lazily so missing cookies still return 401 before Entra config."""
    if get_auth_service in request.app.dependency_overrides:
        return request.app.dependency_overrides[get_auth_service]()
    return get_auth_service(get_entra_settings(), session)


def require_current_user(
    request: Request,
    session_token: SessionCookie = None,
    sessions: AuthSessionStore = Depends(get_auth_session_store),
    session: DbSession = None,
) -> CurrentUser:
    if session_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Потрібен вхід через Microsoft",
        )
    user_id = sessions.resolve(session_token)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія недійсна або завершилася",
        )
    service = _resolve_auth_service(request, session)
    try:
        return service.get_current_user(user_id)
    except InvalidSessionError as exc:
        sessions.revoke(session_token)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except BlockedUserError as exc:
        sessions.revoke(session_token)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


def optional_current_user(
    request: Request,
    session_token: SessionCookie = None,
    sessions: AuthSessionStore = Depends(get_auth_session_store),
    session: DbSession = None,
) -> CurrentUser | None:
    """Публічний маршрут лишається доступним без чинної сесії."""
    if session_token is None:
        return None
    try:
        return require_current_user(request, session_token, sessions, session)
    except HTTPException as exc:
        if exc.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN):
            return None
        raise
