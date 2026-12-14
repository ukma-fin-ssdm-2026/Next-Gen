import type {
  BlockedStatus,
  BlockedUser,
  Complaint,
  ComplaintReason,
  ComplaintStatus,
  MessageReport,
  MessageReportReason,
  FeedbackMessage,
  FeedbackStatus,
  LogEntry,
  CategorySuggestion,
  CategorySuggestionStatus,
  Category,
  CurrentUser,
  Listing,
  ListingCreatePayload,
  ListingFilters,
  ListingUpdatePayload,
  ListingWithContact,
  ModerationAction,
  PendingListing,
  AdminSellerReview,
  ChatConversationPage,
  ChatMessage,
  ChatMessagePage,
  ChatStartResult,
  DevAccounts,
  OwnSellerReview,
  PublicProfile,
  NotificationSettings,
  NotificationSettingsUpdate,
  SellerContact,
  TelegramLink,
  SellerRating,
  UploadedImage,
} from "./types";

const API_ROOT = "/api/v1";
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export class ApiError extends Error {
  public readonly status: number;

  constructor(
    status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function errorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          item && typeof item === "object" && "msg" in item
            ? String((item as { msg: unknown }).msg)
            : String(item),
        )
        .join(" · ");
    }
  }
  return fallback;
}

/** Пропускає в динамічні сегменти API лише UUID. */
function segment(value: string): string {
  const normalized = value.trim();
  if (!UUID_PATTERN.test(normalized)) {
    throw new Error("Некоректний ідентифікатор ресурсу");
  }
  return normalized.toLowerCase();
}

/** Будує лише same-origin URL усередині API-префікса. */
function apiUrl(path: string): URL {
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\\") || path.split("?")[0].split("/").some((part) => part === "..")) {
    throw new Error("Некоректний шлях запиту");
  }
  const url = new URL(`${API_ROOT}${path}`, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith(`${API_ROOT}/`)) {
    throw new Error("Некоректна адреса запиту");
  }
  return url;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  return (await apiFetchWithHeaders<T>(path, init)).data;
}

async function apiFetchWithHeaders<T>(path: string, init?: RequestInit): Promise<{ data: T; headers: Headers }> {
  const response = await fetch(apiUrl(path), {
    credentials: "include",
    ...init,
    headers: {
      ...(init?.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });

  if (!response.ok) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    throw new ApiError(
      response.status,
      errorMessage(payload, `Помилка запиту (${response.status})`),
    );
  }

  if (response.status === 204) return { data: undefined as T, headers: response.headers };
  return { data: (await response.json()) as T, headers: response.headers };
}

export function loginUrl(returnTo?: string, devAccount?: string): string {
  const baseUrl = `${API_ROOT}/auth/login`;
  const params = new URLSearchParams();
  if (returnTo) params.set("next", returnTo);
  if (devAccount) params.set("dev_account", devAccount);
  const query = params.toString();
  return query ? `${baseUrl}?${query}` : baseUrl;
}

export function getDevAccounts(): Promise<DevAccounts> {
  return apiFetch<DevAccounts>("/auth/dev-accounts");
}

export function getCurrentUser(): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/auth/me");
}

export function logout(): Promise<void> {
  return apiFetch<void>("/auth/logout", { method: "POST" });
}

export function getCategories(): Promise<Category[]> {
  return apiFetch<Category[]>("/categories");
}

export function createCategory(payload: { name: string; slug: string; description?: string | null }): Promise<Category> {
  return apiFetch<Category>("/categories", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateCategory(
  categoryId: string,
  payload: { name?: string; slug?: string; description?: string | null; is_active?: boolean },
): Promise<Category> {
  return apiFetch<Category>(`/categories/${segment(categoryId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export interface ListingPage {
  items: Listing[];
  total: number;
}

export async function getListings(
  filters: ListingFilters,
  limit = 100,
  skip = 0,
): Promise<ListingPage> {
  // Кожне значення екрануємо encodeURIComponent: фільтри походять з відповідей
  // сервера (id категорій) і введення користувача (q, ціна).
  const pairs: Array<[string, string]> = [
    ["limit", String(limit)],
    ["skip", String(skip)],
    ["sort", filters.sort],
  ];
  if (filters.q.trim()) pairs.push(["q", filters.q.trim()]);
  if (filters.categoryId) pairs.push(["category_id", filters.categoryId]);
  if (filters.minPrice) pairs.push(["min_price", filters.minPrice]);
  if (filters.maxPrice) pairs.push(["max_price", filters.maxPrice]);
  const query = pairs.map(([key, value]) => `${key}=${encodeURIComponent(value)}`).join("&");
  const response = await apiFetchWithHeaders<Listing[]>(`/listings?${query}`);
  const total = Number(response.headers.get("X-Total-Count"));
  return { items: response.data, total: Number.isFinite(total) && total >= 0 ? total : response.data.length };
}

export function getListing(listingId: string): Promise<Listing> {
  return apiFetch<Listing>(`/listings/${segment(listingId)}`);
}

export function uploadListingImages(files: File[]): Promise<UploadedImage[]> {
  const body = new FormData();
  files.forEach((file) => body.append("files", file));
  return apiFetch<UploadedImage[]>("/listings/images", { method: "POST", body });
}

export function createListing(payload: ListingCreatePayload): Promise<ListingWithContact> {
  return apiFetch<ListingWithContact>("/listings", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getMyListings(): Promise<Listing[]> {
  return apiFetch<Listing[]>("/listings/my");
}

export function updateListing(listingId: string, payload: ListingUpdatePayload): Promise<Listing> {
  return apiFetch<Listing>(`/listings/${segment(listingId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteListing(listingId: string): Promise<void> {
  return apiFetch<void>(`/listings/${segment(listingId)}`, { method: "DELETE" });
}

export function getFavorites(): Promise<Listing[]> {
  return apiFetch<Listing[]>("/favorites");
}

export function addFavorite(listingId: string): Promise<void> {
  return apiFetch<void>(`/favorites/${segment(listingId)}`, { method: "POST" });
}

export function removeFavorite(listingId: string): Promise<void> {
  return apiFetch<void>(`/favorites/${segment(listingId)}`, { method: "DELETE" });
}

export function getSellerContact(listingId: string): Promise<SellerContact> {
  return apiFetch<SellerContact>(`/listings/${segment(listingId)}/contact`);
}

export function getNotificationSettings(): Promise<NotificationSettings> {
  return apiFetch<NotificationSettings>("/me/notifications");
}

export function updateNotificationSettings(payload: NotificationSettingsUpdate): Promise<NotificationSettings> {
  return apiFetch<NotificationSettings>("/me/notifications", { method: "PATCH", body: JSON.stringify(payload) });
}

export function startTelegramLink(): Promise<TelegramLink> {
  return apiFetch<TelegramLink>("/me/telegram/link", { method: "POST" });
}

export function unlinkTelegram(): Promise<NotificationSettings> {
  return apiFetch<NotificationSettings>("/me/telegram", { method: "DELETE" });
}

export function moderateListing(listingId: string, reason: string): Promise<void> {
  return apiFetch<void>(`/admin/listings/${segment(listingId)}/withdraw`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/** Черга авто-модерації: найстаріші першими; `total` — повна кількість у черзі. */
export async function getPendingListings(skip = 0, limit = 100): Promise<{ items: PendingListing[]; total: number }> {
  const response = await apiFetchWithHeaders<PendingListing[]>(`/admin/listings/pending?skip=${skip}&limit=${limit}`);
  const total = Number(response.headers.get("X-Total-Count"));
  return { items: response.data, total: Number.isFinite(total) && total >= 0 ? total : response.data.length };
}

export function approveListing(listingId: string, reason?: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>(`/admin/listings/${segment(listingId)}/approve`, {
    method: "POST",
    body: JSON.stringify(reason ? { reason } : {}),
  });
}

export function rejectListing(listingId: string, reason: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>(`/admin/listings/${segment(listingId)}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function updateProfile(payload: { display_name?: string; contact?: string | null }): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/auth/me", { method: "PATCH", body: JSON.stringify(payload) });
}

export function uploadAvatar(file: File): Promise<CurrentUser> {
  const body = new FormData();
  body.append("file", file);
  return apiFetch<CurrentUser>("/auth/me/avatar", { method: "PUT", body });
}

export function deleteAvatar(): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/auth/me/avatar", { method: "DELETE" });
}

export function getPublicProfile(userId: string): Promise<PublicProfile> {
  return apiFetch<PublicProfile>(`/users/${segment(userId)}`);
}

export function blockUser(userId: string, reason: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>(`/admin/users/${segment(userId)}/block`, { method: "POST", body: JSON.stringify({ reason }) });
}

export function getCategorySuggestions(status: CategorySuggestionStatus = "PENDING"): Promise<CategorySuggestion[]> {
  return apiFetch<CategorySuggestion[]>(`/category-suggestions?status=${encodeURIComponent(status)}`);
}

export function approveCategorySuggestion(
  suggestionId: string,
  overrides: { name?: string; slug?: string } = {},
): Promise<CategorySuggestion> {
  return apiFetch<CategorySuggestion>(`/category-suggestions/${segment(suggestionId)}/approve`, {
    method: "POST",
    body: JSON.stringify(overrides),
  });
}

export function rejectCategorySuggestion(suggestionId: string, reason: string): Promise<CategorySuggestion> {
  return apiFetch<CategorySuggestion>(`/category-suggestions/${segment(suggestionId)}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function blockUserByEmail(email: string, reason: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>("/admin/users/block-by-email", { method: "POST", body: JSON.stringify({ email, reason }) });
}

export function unblockUserByEmail(email: string, reason: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>("/admin/users/unblock-by-email", { method: "POST", body: JSON.stringify({ email, reason }) });
}

export function unblockUser(userId: string, reason: string): Promise<ModerationAction> {
  return apiFetch<ModerationAction>(`/admin/users/${segment(userId)}/unblock`, { method: "POST", body: JSON.stringify({ reason }) });
}

export function getBlockedStatus(): Promise<BlockedStatus> {
  return apiFetch<BlockedStatus>("/auth/blocked-status");
}

export function getBlockedUsers(): Promise<BlockedUser[]> {
  return apiFetch<BlockedUser[]>("/admin/users/blocked");
}

export function submitComplaint(listingId: string, reason: ComplaintReason, details: string): Promise<Complaint> {
  return apiFetch<Complaint>(`/listings/${segment(listingId)}/complaints`, { method: "POST", body: JSON.stringify({ reason, details }) });
}

export function getComplaints(status?: ComplaintStatus): Promise<Complaint[]> {
  return apiFetch<Complaint[]>(`/admin/complaints${status ? `?status=${encodeURIComponent(status)}` : ""}`);
}

export function resolveComplaint(complaintId: string, status: Exclude<ComplaintStatus, "OPEN">, note: string): Promise<Complaint> {
  return apiFetch<Complaint>(`/admin/complaints/${segment(complaintId)}/resolve`, { method: "POST", body: JSON.stringify({ status, note }) });
}

export function reportChatMessage(conversationId: string, messageId: string, reason: MessageReportReason, details: string): Promise<void> {
  return apiFetch<void>(`/conversations/${segment(conversationId)}/messages/${segment(messageId)}/report`, { method: "POST", body: JSON.stringify({ reason, details }) });
}

export function getMessageReports(): Promise<MessageReport[]> {
  return apiFetch<MessageReport[]>("/admin/message-reports");
}

export function resolveMessageReport(reportId: string, status: Exclude<ComplaintStatus, "OPEN">, note: string): Promise<MessageReport> {
  return apiFetch<MessageReport>(`/admin/message-reports/${segment(reportId)}/resolve`, { method: "POST", body: JSON.stringify({ status, note }) });
}

export function submitFeedback(subject: string, message: string): Promise<FeedbackMessage> {
  return apiFetch<FeedbackMessage>("/feedback", { method: "POST", body: JSON.stringify({ subject, message }) });
}

export function getFeedback(status?: FeedbackStatus): Promise<FeedbackMessage[]> {
  return apiFetch<FeedbackMessage[]>(`/admin/feedback${status ? `?status=${encodeURIComponent(status)}` : ""}`);
}

export function resolveFeedback(feedbackId: string): Promise<FeedbackMessage> {
  return apiFetch<FeedbackMessage>(`/admin/feedback/${segment(feedbackId)}/resolve`, { method: "POST" });
}

export function getActivityLog(kind: "users" | "admins", skip = 0, limit = 100): Promise<LogEntry[]> {
  return apiFetch<LogEntry[]>(`/admin/logs/${kind}?skip=${skip}&limit=${limit}`);
}

export function getSellerRating(sellerId: string): Promise<SellerRating> {
  return apiFetch<SellerRating>(`/users/${segment(sellerId)}/rating`);
}

export function setSellerReview(sellerId: string, rating: number, listingId?: string): Promise<OwnSellerReview> {
  return apiFetch<OwnSellerReview>(`/users/${segment(sellerId)}/review`, {
    method: "PUT",
    body: JSON.stringify({ rating, ...(listingId ? { listing_id: segment(listingId) } : {}) }),
  });
}

export function deleteSellerReview(sellerId: string): Promise<void> {
  return apiFetch<void>(`/users/${segment(sellerId)}/review`, { method: "DELETE" });
}

export function getAdminReviews(skip = 0, limit = 100): Promise<AdminSellerReview[]> {
  return apiFetch<AdminSellerReview[]>(`/admin/reviews?skip=${skip}&limit=${limit}`);
}

export function hideSellerReview(reviewId: string, reason: string): Promise<AdminSellerReview> {
  return apiFetch<AdminSellerReview>(`/admin/reviews/${segment(reviewId)}/hide`, { method: "POST", body: JSON.stringify({ reason }) });
}

export function restoreSellerReview(reviewId: string): Promise<AdminSellerReview> {
  return apiFetch<AdminSellerReview>(`/admin/reviews/${segment(reviewId)}/restore`, { method: "POST" });
}

/** Активні оголошення продавця для його публічного профілю (`GET /listings?seller_id=`). */
export async function getSellerListings(sellerId: string, limit = 24, skip = 0): Promise<ListingPage> {
  const response = await apiFetchWithHeaders<Listing[]>(
    `/listings?seller_id=${encodeURIComponent(segment(sellerId))}&limit=${limit}&skip=${skip}&sort=newest`,
  );
  const total = Number(response.headers.get("X-Total-Count"));
  return { items: response.data, total: Number.isFinite(total) && total >= 0 ? total : response.data.length };
}

// --- Чат між користувачами (ADR-005) ---

export function startConversation(listingId: string, body: string): Promise<ChatStartResult> {
  return apiFetch<ChatStartResult>(`/listings/${segment(listingId)}/conversation`, { method: "POST", body: JSON.stringify({ body }) });
}

export function getConversations(cursor?: string | null, limit = 30): Promise<ChatConversationPage> {
  const query = `limit=${limit}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
  return apiFetch<ChatConversationPage>(`/conversations?${query}`);
}

export async function getUnreadCount(): Promise<number> {
  return (await apiFetch<{ unread_count: number }>("/conversations/unread-count")).unread_count;
}

/** Без курсора — останні повідомлення; `before` гортає історію, `after` — опитування нових. */
export function getMessages(
  conversationId: string,
  options: { before?: string | null; after?: string | null; limit?: number } = {},
): Promise<ChatMessagePage> {
  const pairs: string[] = [`limit=${options.limit ?? 50}`];
  if (options.before) pairs.push(`before=${encodeURIComponent(options.before)}`);
  else if (options.after) pairs.push(`after=${encodeURIComponent(options.after)}`);
  return apiFetch<ChatMessagePage>(`/conversations/${segment(conversationId)}/messages?${pairs.join("&")}`);
}

export function sendChatMessage(conversationId: string, body: string, replyToId?: string): Promise<ChatMessage> {
  return apiFetch<ChatMessage>(`/conversations/${segment(conversationId)}/messages`, {
    method: "POST",
    body: JSON.stringify(replyToId ? { body, reply_to_id: replyToId } : { body }),
  });
}

export function markConversationRead(conversationId: string, through?: string | null): Promise<void> {
  const query = through ? `?through=${encodeURIComponent(through)}` : "";
  return apiFetch<void>(`/conversations/${segment(conversationId)}/read${query}`, { method: "POST" });
}
