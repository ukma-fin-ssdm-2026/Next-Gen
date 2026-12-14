# Документація проєктування API (API Design)

## 1. Ресурсна модель та поля ресурсу

Основний ресурс у нашій системі — це **Оголошення (Listings)**.

- **URI-корінь:** `/api/v1/listings`

### Поля ресурсу Оголошення (Resource Fields)

| Назва поля | Тип даних | Обмеження / Валідація | Опис | Видимість / Схеми |
|---|---|---|---|---|
| `id` | `UUID` | Auto UUID v4 | Унікальний ідентифікатор оголошення | Всі відповіді (`ListingPublicResponse`, `ListingResponse`) |
| `title` | `string` | min: 3, max: 100 | Назва оголошення | Всі схеми (`ListingBase`, `Create`, `Update`, `Response`) |
| `description` | `string` | min: 0, max: 2000; у `ListingCreate` поле можна не передавати, порожнє значення дозволене | Необов’язковий опис товару | Всі схеми (`ListingBase`, `Create`, `Update`, `Response`) |
| `price` | `number` (float) | 0 ≤ price ≤ 100 000 000 (поза межами — `422`) | Ціна в гривнях | Всі схеми (`ListingBase`, `Create`, `Update`, `Response`) |
| `category_id` | `UUID` | Valid UUID (необов'язковий у `ListingCreate`, якщо передано `suggested_category_name`) | Унікальний ідентифікатор категорії | Всі схеми (`ListingBase`, `Create`, `Update`, `Response`) |
| `suggested_category_name` | `string` | Optional, min: 2, max: 40 після `strip`, без керівних символів | Пропозиція нової категорії (`FR-015`). Оголошення публікується в категорії «Інше» до рішення адміністратора | **Приватне поле:** `ListingCreate`, `ListingResponse`. **Відсутнє в `ListingPublicResponse`** |
| `condition` | `string` | Enum: `NEW`, `LIKE_NEW`, `GOOD`, `USED`, `FOR_PARTS` | Стан товару в оголошенні (`FR-002`) | Всі схеми (`ListingBase`, `Create`, `Update`, `Response`) |
| `image_urls` / `images` | `array` | min: 1, max: 10, валідні серверні ключі або `/uploads/` | Фотографії оголошення з thumbnail та порядком відображення (`FR-002`, `TM-03`). Довільні зовнішні URL відхиляються | `image_urls` у `ListingCreate`/`ListingUpdate`; `images` (`ListingImageResponse`) у відповідях |
| `contact` | `string` | Required on create | Контактні дані продавця (Telegram / Email). Це один рядок до 200 символів: веб-клієнт за домовленістю додає в нього необов'язкові рядки `Тел.: ...` і `Локація: ...` (див. [frontend.md](../frontend/frontend.md#контакт-телефон-і-локація)); окремих полів телефону й локації в API немає | **Приватне поле:** `ListingCreate`, `ListingUpdate`, `ListingResponse`. **Відсутнє в `ListingPublicResponse`** |
| `user_id` | `UUID` | Auto UUID v4 | Унікальний ідентифікатор автора | Всі відповіді (`ListingPublicResponse`, `ListingResponse`) |
| `status` | `string` | Enum: `ACTIVE`, `WITHDRAWN`, `REMOVED_BY_MODERATOR`, `RESERVED`, `SOLD` | Поточний стан оголошення | Всі відповіді (`ListingPublicResponse`, `ListingResponse`) |
| `created_at` | `string` (datetime) | ISO 8601 | Дата та час створення оголошення | Всі відповіді (`ListingPublicResponse`, `ListingResponse`) |
| `updated_at` | `string` (datetime) | ISO 8601 | Дата та час останнього оновлення | Всі відповіді (`ListingPublicResponse`, `ListingResponse`) |

---

## 2. Ключові проєктні рішення (Design Decisions)

### 2.1 Code-First підхід та автогенерація документації
- **Рішення:** Обрано розробку на FastAPI з Pydantic v2 замість ручного складання OpenAPI YAML файлу.
- **Обґрунтування:** Код є єдиним джерелом істини (Single Source of Truth). Всі правила валідації, опис полів `Field(...)` та статус-коди прописуються в Python-коді. Скрипт `scripts/generate_openapi.py` зчитує анотації додатка і генерує актуальний `openapi-generated.yaml` без людського фактора.

### 2.2 Захист персональних даних та публічна схема (SEC-002, QA-SEC-01)
- **Рішення:** Розділення схем відповідей на `ListingPublicResponse` та `ListingResponse`.
- **Обґрунтування:** Для захисту конфіденційності контактні дані продавця (`contact`) та службова назва запропонованої категорії (`suggested_category_name`) виключені з публічної схеми `ListingPublicResponse`, яка використовується для загального списку оголошень (`GET /api/v1/listings`), перегляду по ID (`GET /api/v1/listings/{id}`), історії оголошень продавця (`GET /api/v1/listings/my`) та відповіді часткового оновлення (`PATCH /api/v1/listings/{id}`). Повне представлення `ListingResponse` з контактами та `suggested_category_name` повертається лише власнику при створенні (`POST /api/v1/listings`).

### 2.3 Пагінація, фільтрація та сортування
- **Рішення:** Підтримка query-параметрів `skip`, `limit`, `category_id`, `q`, `min_price`, `max_price`, `seller_id` та `sort` в ендпоінті `GET /api/v1/listings`.
- **Обґрунтування:**
  - `skip` (default 0, ge=0) — параметр зсуву для пагінації. Загальна кількість знайдених оголошень повертається в заголовку відповіді `X-Total-Count`, за ним фронтенд будує нумеровані сторінки.
  - `limit` (default 10, ge=1, le=100) — обмеження розміру сторінки для запобігання перевантаженню сервера.
  - `category_id` (Optional[UUID]) — точкова фільтрація за категорією товару.
  - `seller_id` (Optional[UUID]) — лише активні оголошення вказаного продавця для публічного профілю продавця; зняті й чужі оголошення не повертаються, контакт не включається.
  - `q` (Optional[str]) — текстовий пошук за назвою та описом (FR-007).
  - `min_price` і `max_price` (Optional[float], ge=0) — межі ціни.
  - `sort` (`newest`, `oldest`, `price_asc` або `price_desc`, default `newest`) — порядок за датою публікації або за ціною; за однакової ціни спершу новіші (FR-008).

### 2.4 Microsoft Entra ID та ідентифікація автора змін (SEC-001, TM-02)
- **Рішення:** `user_id` завжди призначається на сервері із `CurrentUser` (`require_current_user`). Роутер `/api/v1/auth` реалізує Microsoft Entra ID Authorization Code Flow через MSAL, створює непрозору server-side сесію та повторно читає локального `User` для кожного захищеного запиту (`POST /api/v1/listings`, `PATCH /api/v1/listings/{id}`, `DELETE /api/v1/listings/{id}`, `GET /api/v1/listings/my`, `POST /api/v1/listings/images`, `POST /api/v1/category-suggestions`). Клієнтські заголовки (`X-Actor-Id`) або поля `user_id`/`proposer_id` ніколи не довіряються.
- **Обґрунтування:** Microsoft-токени та `client_secret` не потрапляють у React/browser. Cookie містить лише випадковий ID сесії з `HttpOnly` та `SameSite=Lax`; у production додається `Secure`. Серверні сесії, «квитки» блокування й стан OIDC-входу зберігаються в PostgreSQL (таблиці `auth_sessions`, `oidc_flows`; у БД лише sha256-хеш токена), тож їх бачать усі воркери API й вони переживають перезапуск; без `DATABASE_URL` (розробка, тести) використовується пам'ять процесу.

### 2.5 Семантика часткового оновлення (PATCH замість PUT)
- **Рішення:** Використання HTTP методу `PATCH` замість `PUT` для модифікації оголошення.
- **Обґрунтування:** Модель `ListingUpdate` дозволяє передавати лише ті поля, які змінюються. Використання `PATCH` відповідає специфікації REST і унеможливлює ненавмисне скидання відсутніх у запиті полів у `null`. При спробі передати `null` у обов'язкове поле сервер повертає контрольовану помилку `422 Unprocessable Entity` замість `500 Internal Server Error`.

### 2.6 Обране (FR-009)
- **Рішення:** Обране — окремий ресурс `/api/v1/favorites`, прив'язаний до `CurrentUser` із серверної сесії (`require_current_user`, cookie `baraholka_session`). `X-Actor-Id`, а також `user_id` у path, query чи body не враховуються: без валідної сесії — 401, заблокований користувач — 403. `POST /api/v1/favorites/{listing_id}` ідемпотентний: повторне додавання повертає наявний запис без дубліката.
- **Обґрунтування:** Обране одного користувача недоступне іншим (TM-02). Список повертає `ListingPublicResponse`, тож контакти продавців через обране не розкриваються (SEC-002). Додати можна лише активне оголошення (404 для знятого чи неіснуючого), а зняття оголошення власником одразу прибирає його з обраного всіх користувачів.

### 2.7 Категорії оголошень та пропозиції нових категорій (FR-012, FR-015)
- **Рішення:** Ресурс `/api/v1/categories` надає публічний перегляд активних категорій для фільтрації каталогу (`GET /api/v1/categories`, `GET /api/v1/categories/{id}`) та захищені адміністративні маршрути (`POST /api/v1/categories`, `PATCH /api/v1/categories/{id}`). Ресурс `/api/v1/category-suggestions` (а також поле `suggested_category_name` у `POST /api/v1/listings`) дозволяє автентифікованому продавцеві запропонувати нову категорію (2–40 символів після `strip`, без керівних символів).
- **Модерація та квоти (`FR-015` / `US-010`):**
  - До розгляду адміністратором оголошення публікується в категорії «Інше» (`55555555-5555-5555-5555-555555555555`) зі збереженням зв'язку `suggested_category_id`.
  - Пропозиція не може дублювати існуючу активну чи деактивовану категорію або іншу `PENDING`-пропозицію (повертається `409 Conflict` із посиланням на існуючу категорію).
  - Діє квота не більше 3 пропозицій у статусі `PENDING` на одного користувача; перевищення повертає `429 Too Many Requests`.
  - Схвалення (`POST /api/v1/category-suggestions/{id}/approve`, опційне тіло `{"name": "..."}`) атомарно створює активну категорію, переносить усі активні оголошення цієї пропозиції з категорії «Інше» до нової категорії (не чіпаючи `WITHDRAWN` і змінені вручну), переводить пропозицію в `APPROVED` і записує `ModerationAction` (`APPROVE_CATEGORY`).
  - Відхилення (`POST /api/v1/category-suggestions/{id}/reject`, обов'язкова причина 5–500 символів) залишає оголошення в «Інше», очищує `suggested_category_id`, переводить пропозицію в `REJECTED` і записує `ModerationAction` (`REJECT_CATEGORY`). Повторний розгляд вже обробленої пропозиції повертає `409 Conflict`.

### 2.7a Скарги, звернення, журнали дій і блокування (FR-013, FR-016, FR-017, FR-018)
- **Скарги:** `POST /api/v1/listings/{id}/complaints` (`{reason, details}`; автор — із сесії; 404 для неактивного, 422 для власного оголошення чи `OTHER` без опису, 409 для повтору). Адміністратор: `GET /api/v1/admin/complaints?status=`, `POST /api/v1/admin/complaints/{id}/resolve` (`{status: RESOLVED|DISMISSED, note}`; повторний розгляд — 409).
- **Звернення:** `POST /api/v1/feedback` (`{subject, message}`); адміністратор: `GET /api/v1/admin/feedback?status=`, `POST /api/v1/admin/feedback/{id}/resolve`.
- **Журнали (лише `ADMIN`):** `GET /api/v1/admin/logs/users` і `GET /api/v1/admin/logs/admins` (`skip`, `limit` ≤ 500). Розділення — за видом дії: журнал адміністраторів містить дії, доступні лише адміністраторам (записи модерації, розгляд скарг і звернень), а журнал користувачів — усе решту. Записи незмінні.
- **Блокування:** `GET /api/v1/admin/users/blocked` повертає заблокованих із причиною та часом (зберігаються в БД). `GET /api/v1/auth/blocked-status` повертає `{is_blocked, reason, blocked_at}` для користувача з сесією або з коротким (10 хв) HttpOnly-квитком `baraholka_blocked_notice`, який `/auth/callback` видає заблокованому замість сесії та перенаправляє на `/?blocked=1`. Квиток не дає доступу до інших ендпоінтів.

### 2.8 Контакт продавця (FR-010, SEC-002)
- **Рішення:** Контакт продавця віддається лише окремим ресурсом `GET /api/v1/listings/{listing_id}/contact` і лише для `CurrentUser` із серверної сесії (`require_current_user`). Публічні схеми каталогу, деталей і обраного (`ListingPublicResponse`) поля `contact` не мають. Відповідь має `Cache-Control: no-store`.
- **Обґрунтування:** Окремий endpoint робить кожне розкриття контакту явною дією автентифікованого користувача і не змішує його з публічними відповідями (SEC-002, TM-05). Без сесії — 401, заблокований користувач — 403, неіснуюче або зняте оголошення — 404.
- **Склад відповіді:** `contact` (контакт з оголошення; частини `Тел.: …` і `Локація: …` прибираються, якщо продавець їх приховав), необов'язкові `email` (пошта акаунта продавця) і `telegram` (`@username`, якщо підключений). `email` і `telegram` відсутні, коли продавець їх приховав; пошту ховати можна лише поки видно Telegram, тож покупець завжди має хоча б один із двох. Власник оголошення отримує свій `contact` без фільтрації, щоб редагування не стирало приховані частини.

### 2.9 Адміністративна модерація (FR-011)
- **Рішення:** Окремий маршрут `POST /api/v1/admin/listings/{listing_id}/withdraw` з тілом `{"reason": "..."}`; власницький `DELETE /api/v1/listings/{id}` не змінюється. Роль `ADMIN` перевіряється лише з `CurrentUser`, який `require_current_user` щоразу перечитує з локального запису користувача. Причина обов'язкова: 5–500 символів, інакше 422. Успіх — 201 із записом `ModerationAction`.
- **Обґрунтування:** Модерація — окрема дія з іншим актором і обов'язковим аудитом, тому має власний ресурс, а не прапорець у власницькому `DELETE`. Оголошення не видаляється фізично, а переходить у `WITHDRAWN`, тож історія і причина зберігаються. Зміна статусу, очищення обраного й запис `ModerationAction` виконуються в одній транзакції сесії запиту (`get_db_session`: commit наприкінці, rollback при помилці). Рядок оголошення читається через `get_for_update` (`SELECT ... FOR UPDATE`), тож паралельний запит на те саме оголошення чекає завершення першого, бачить `WITHDRAWN` і отримує 404 — дубліката аудиту немає.

### 2.10 Завантаження, нормалізація та зберігання фотографій (FR-002, TM-03, TM-08)
- **Контракт:** Окремий маршрут `POST /api/v1/listings/images` (`multipart/form-data`, поле `files`, від 1 до 10 файлів до 10 МБ кожен). Захищено перевіркою валідної серверної сесії (`require_current_user`).
- **Безпека та нормалізація:**
  - Дозволені формати: JPEG, PNG, WebP, HEIC та HEIF. Декодування HEIC/HEIF здійснюється через бібліотеку `pillow-heif`, а результат нормалізується у формат WebP.
  - Валідація здійснюється виключно за фактичним декодуванням байтів вмісту, а не за розширенням файла або заголовком `Content-Type`.
  - Відхиляються SVG, анімовані зображення (GIF, APNG, анімований WebP), відеофайли / Live Photo (`.mov`, `.mp4`), RAW/DNG та невідомі формати (HTTP 422).
  - Захист від decompression bomb: ліміт 25 млн пікселів і перехоплення `Image.DecompressionBombError` / `Warning`.
  - Застосовується EXIF-orientation, після чого всі метадані (EXIF, XMP, GPS, ICC-профілі) повністю видаляються.
  - Основне зображення зменшується до 1600 px по довшій стороні (без апскейлу малих зображень) та стискається у WebP з quality=80.
  - Генерується thumbnail із довшою стороною до 400 px у WebP quality=80.
  - Сервер генерує випадковий UUID v4 для кожного збереженого файла (`<uuid>.webp`, `<uuid>_thumb.webp`), ігноруючи назву та шлях, передані клієнтом (захист від path traversal і колізій).
  - Потокове читання файлів по одному без одночасного утримання всього пакета в оперативній пам'яті; атомарний відкат пакета, якщо будь-який файл невалідний або перевищує 10 МБ.
  - Захист від виснаження сховища незавершеними завантаженнями (`TM-08`): кожне staged-завантаження прив'язується до `current_user.user_id` (інший користувач не може прикріпити чужий `storage_key`), діють TTL (30 хвилин) з автоматичним очищенням незавершених файлів, квота незавершених завантажень (до 20 фото на користувача) та rate limit (до 10 запитів на хвилину на користувача).
  - При оновленні фотографій оголошення (`PATCH /api/v1/listings/{id}`) замінені й більше не використовувані файли автоматично видаляються з диска.
  - Файли зберігаються через адаптер `LocalImageStorage` (підключений у production DI за замовчуванням через `get_image_storage_dir()`) у зовнішньому Docker volume, змонтованому поза writable layer API-контейнера. Контракт `ImageStorage` абстрагований для безшовної майбутньої заміни на S3-сумісне сховище.
- **Віддача фото:** `GET /uploads/{storage_key}` (службовий маршрут поза OpenAPI) повертає `200 image/webp` з `Cache-Control: public, max-age=86400, immutable`; `404 Not Found` для некоректного ключа чи відсутнього файлу; `503 Service Unavailable` з `Retry-After: 30` і `Cache-Control: no-store`, якщо том зі фото недоступний (немає прав, помилка диска; збій записується в лог, REL-02). Інші непередбачені помилки дають `500` і не маскуються під `404`.

---

### 2.11 Оцінки продавців (FR-019, FR-020)

- `PUT /users/{seller_id}/review` приймає JSON з цілим `rating` від 1 до 5 і необов'язковим `listing_id`. Автор береться із сесії. Наявний запис зберігає свій `review_id`, час створення та стан модерації. `DELETE` видаляє власну оцінку. Для прихованої оцінки сервер залишає запис модерації з `deleted_at`. Повторний PUT повертає 200 і оновлює той самий прихований запис. Відновлення з позначкою видалення знімає обмеження для майбутніх оцінок, і видалена автором оцінка залишається відсутньою. Сукупний ліміт — 10 успішних PUT/DELETE за рухомі 24 години на автора.
- Публічний `GET /users/{seller_id}/rating` повертає `average`, `count`, `distribution` лише для видимих оцінок. `distribution` — об'єкт із ключами `"1"`–`"5"` і кількістю оцінок. Якщо `count` нижчий за `REVIEW_MIN_COUNT_TO_DISPLAY` (типово 1), `average` і `distribution` дорівнюють `null`. Чинна сесія автора додає `my_rating`, якщо він має оцінку цього продавця. Відповідь має `Cache-Control: private, no-store`.
- `GET /listings/{listing_id}` використовує `ListingDetailPublicResponse` з `seller_rating {average, count}`. Каталог, пошук, обране й власна історія зберігають наявні схеми та не запитують оцінки.
- `GET /admin/reviews` повертає рядки оцінок разом із `author_stats {total_count, recent_count, recent_one_star_count}`. Останні два лічильники стосуються оцінок, створених в останні 24 години, незалежно від фільтрів списку. Параметри `seller_id` і `author_id` необов'язкові; `skip` типово 0, `limit` типово 50 (1–100).
- Приховування приймає `{"reason": "..."}` (5–500 символів після обрізання пробілів), відновлення очищає поточні метадані приховування або прибирає запис, видалений автором. Поле `deleted_at` доступне в адміністративних відповідях. Журнал адміністраторів зберігає повну причину в історії після відновлення. Повторний запит, що залишає статус без змін, повертає поточну оцінку без повторного запису в журнал.

### 2.12 Вбудований чат між користувачами (ADR-005, FR-021, FR-022, SEC-003, PERF-002)

- **Автентифікація й приватність:** усі 6 маршрутів чату вимагають дійсної серверної сесії (`require_current_user`, cookie `baraholka_session`). Анонімний запит чи підроблені `X-Actor-Id`/`X-Actor-Role` повертають `401 Unauthorized`; заблокований користувач — `403 Forbidden`. Клієнтські поля `sender_id`, `user_id`, `email`, `role`, `owner_id` у тілі запитів відхиляються (`extra="forbid"`, `422`). У жодній відповіді чату не передаються `email`, профільні контакти чи `Listing.contact` (у `other` лише `user_id`, `display_name`, `avatar_url`). Усі відповіді чату містять заголовок `Cache-Control: no-store`. Текст повідомлень і cookie не потрапляють до логів помилок чи журналу дій.
- **Захист від IDOR (`SEC-003`):** спроба не-учасника (включно з `ADMIN`) прочитати повідомлення, надіслати повідомлення або позначити прочитаною чужу розмову повертає `404 Not Found` із тим самим тілом, що й для неіснуючої розмови.
- **Початок розмови (`POST /api/v1/listings/{listing_id}/conversation`):** створює або знаходить єдину розмову між поточним користувачем і продавцем `ACTIVE`-оголошення та атомарно надсилає обов'язкове перше повідомлення з карткою оголошення (`201 Created`, якщо розмова створена вперше; `200 OK`, якщо розмова між парою вже існувала — навіть при старті з іншого оголошення чи у зворотному напрямку). Спроба написати самому собі повертає `403 Forbidden`. Подія `CONVERSATION_STARTED` фіксується в журналі дій користувачів лише при створенні нової розмови. У v1 немає початку розмови через довільний `/users/{id}` або публічного пошуку користувачів.
- **Повідомлення, картка оголошення та курсори:** текст повідомлення валідується в межах 1–1000 символів після обрізання пробілів (без керівних, окрім переносу рядка, і Unicode bidi-символів — інакше `422`) і повертається як звичайний рядок без перетворення посилань на HTML. У `POST /conversations/{conversation_id}/messages` необов'язковий `listing_id` приймається лише для `ACTIVE`-оголошення одного з учасників розмови; для чужого, знятого або неіснуючого оголошення повертається однаковий `404 Not Found`. Якщо раніше прикріплене оголошення згодом знято, картка повертає лише `available: false` («Оголошення знято») з порожніми `title`, `price`, `image_url`.
- **Відповідь на повідомлення:** `POST /conversations/{conversation_id}/messages` приймає необов'язкове `reply_to_id`. Воно має вказувати на повідомлення цієї ж розмови, інакше `422` (відповідь однакова для чужого й вигаданого id). Відповідь API містить `reply_to` — `{message_id, sender_id, is_own, body}` із текстом, скороченим до 140 символів, або `null`, якщо оригінал уже видалено.
- **Скарги на повідомлення:** `POST /conversations/{conversation_id}/messages/{message_id}/report` (`reason`: `SPAM`, `FRAUD`, `ABUSE`, `OTHER`; значення `AUTO` зарезервоване за системою (FR-024) і дає `422`; `details` до 300 символів, для `OTHER` обов'язково) повертає `204`. Скаржитись можна лише на повідомлення співрозмовника у своїй розмові; власне повідомлення дає `422`, повторна скарга `409`, не-учасник і невідоме повідомлення — однакову `404`. Скарга зберігає знімок тексту окремо від оригіналу. Незаблокований адміністратор отримує дані скарги й `body_snapshot` через `GET /admin/message-reports` (необов'язковий `status`) і розглядає скаргу через `POST /admin/message-reports/{report_id}/resolve` (`RESOLVED` або `DISMISSED`, примітка до 500 символів). Успішні відповіді обох адміністративних маршрутів містять `body_snapshot` і повертаються з `Cache-Control: no-store`. Для історії розмови діє перевірка участі за `SEC-003`.
- **Статус «прочитано»:** відповідь `GET /conversations/{conversation_id}/messages` містить `peer_read` — `{created_at, message_id}` останнього повідомлення, яке прочитав співрозмовник, або `null`. Власні повідомлення не новіші за цю позицію (порядок `(created_at, message_id)`) інтерфейс позначає двома галочками, решту — однією («надіслано»). Окремого стану «доставлено на пристрій» немає: у моделі polling доставка збігається з прочитанням. Поле повертається і в polling-відповідях без нових повідомлень.
- **Курсорна пагінація і polling (`PERF-002`):** `GET /conversations` приймає `limit` (1–50, типово 20) і непрозорий `cursor`; `GET /conversations/{conversation_id}/messages` приймає `limit` (1–100, типово 50) та взаємовиключні непрозорі курсори `after` (polling раз на 5 с для отримання нових повідомлень за `<= 10 с`) або `before` (гортання історії назад). Одночасна передача `after` і `before`, а також пошкоджений або підроблений курсор повертають `422 Unprocessable Entity`.
- **Непрочитані та ліміти (`429`):** `GET /conversations/unread-count` повертає лише `{"unread_count": N}`; `POST /conversations/{conversation_id}/read?through=<opaque_cursor>` повертає `204 No Content` і пересуває позначку поточного учасника лише до вже показаного повідомлення, не позначаючи паралельно отримані новіші повідомлення. Без `through` зберігається сумісна поведінка до останнього повідомлення. Перевищення лімітів (`CHAT_MESSAGE_RATE_PER_MINUTE=30` за рухому хвилину або `CHAT_CONVERSATION_STARTS_PER_DAY=10` нових розмов за добу) повертає `429 Too Many Requests` із заголовком `Retry-After`.

Для POST і PATCH оголошення сервер обрізає крайні пробільні символи перед перевіркою довжини назви (3–100) та контакту (3–200). Закоротке значення повертає 422.

### 2.13 Сповіщення про нові повідомлення та контакти (FR-010, FR-014, FR-022)
- **Рішення:** Налаштування віддаються ресурсом `GET/PATCH /api/v1/me/notifications`: канали сповіщень (`email_enabled`, `telegram_enabled`) і що бачать покупці (`email_contact_hidden`, `phone_contact_hidden`, `location_contact_hidden`, `telegram.contact_hidden`). Telegram підключається без віджета: `POST /api/v1/me/telegram/link` повертає одноразове посилання `t.me/<бот>?start=<токен>` (токен діє 10 хв і зберігається як sha256-хеш); користувач натискає Start, Telegram викликає `POST /api/v1/telegram/webhook`, а `DELETE /api/v1/me/telegram` відключає акаунт.
- **Безпека вебхука:** маршрут прихований зі Swagger і приймає лише запити із заголовком `X-Telegram-Bot-Api-Secret-Token`, що збігається з `TELEGRAM_WEBHOOK_SECRET` (інакше `403`). Обробляються лише приватні чати й `/start <токен>`.
- **Інваріант контактів:** `PATCH`, що сховав би і пошту, і Telegram, повертає `409 Conflict`. Телефон у контакті перевіряється (`422` для хибного номера).
- **Сповіщення:** текст повідомлення чату в сповіщення не потрапляє, лише ім'я відправника й посилання. Не частіше одного разу на отримувача й розмову за `NOTIFY_MIN_INTERVAL_SECONDS`.

## 3. Кінцеві точки (Endpoints)

| Метод | URL | Опис | Успішний статус | Статуси помилок |
|---|---|---|---|---|
| `POST` | `/api/v1/listings/images` | Завантажити фотографії оголошення (multipart/form-data, 1..10 файлів) | 201 Created | 401 Unauthorized, 403 Forbidden, 422 Unprocessable Entity, 429 Too Many Requests, 503 Service Unavailable |
| `GET` | `/api/v1/listings` | Отримати список оголошень (з пагінацією, фільтрацією та сортуванням) | 200 OK | 422 Unprocessable Entity, 503 Service Unavailable |
| `GET` | `/api/v1/listings/my` | Отримати історію власних оголошень продавця (активні та зняті, `FR-005`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `POST` | `/api/v1/listings` | Створити нове оголошення (підтримує `suggested_category_name`, `FR-002`, `FR-015`) | 201 Created | 400 Bad Request, 401 Unauthorized, 403 Forbidden, 409 Conflict, 422, 429 Too Many Requests, 503 Service Unavailable |
| `GET` | `/api/v1/listings/{id}` | Отримати деталі оголошення з `seller_rating`, без контактів | 200 OK | 404 Not Found, 422, 503 Service Unavailable |
| `PATCH` | `/api/v1/listings/{id}` | Частково оновити дані оголошення | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `DELETE` | `/api/v1/listings/{id}` | Видалити оголошення | 204 No Content | 401 Unauthorized, 403 Forbidden, 404 Not Found, 503 Service Unavailable |
| `GET` | `/api/v1/favorites` | Отримати власне обране (активні оголошення без контактів, `FR-009`) | 200 OK | 401 Unauthorized, 403 Forbidden (заблокований), 503 Service Unavailable |
| `POST` | `/api/v1/favorites/{listing_id}` | Додати активне оголошення в обране (без дублікатів) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `DELETE` | `/api/v1/favorites/{listing_id}` | Прибрати оголошення з власного обраного | 204 No Content | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `GET` | `/api/v1/listings/{listing_id}/contact` | Отримати контакт продавця активного оголошення (лише з серверною сесією, `FR-010`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `GET` | `/api/v1/me/notifications` | Налаштування сповіщень і видимості контактів (`FR-014`, `FR-022`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `PATCH` | `/api/v1/me/notifications` | Змінити канали сповіщень і те, що бачать покупці; не можна сховати і пошту, і Telegram | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict, 422, 503 Service Unavailable |
| `POST` | `/api/v1/me/telegram/link` | Отримати одноразове посилання на бота для підключення Telegram (діє 10 хв) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `DELETE` | `/api/v1/me/telegram` | Відключити Telegram | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/users/{user_id}/block` | Заблокувати користувача з причиною 5–500 символів; сесії відкликаються, дія записується в журнал (Адміністратор, `FR-013`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict (себе, адміністратор, вже заблоковано), 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/users/{user_id}/unblock` | Розблокувати користувача з причиною (Адміністратор, `FR-013`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict (не заблоковано), 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/users/block-by-email` | Заблокувати користувача за адресою `@ukma.edu.ua` (тіло `{email, reason}`; адреса не потрапляє в URL; лише для тих, хто вже входив; ті самі правила, що й для блокування за ID, `FR-013`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found (адреси немає в системі), 409 Conflict, 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/users/unblock-by-email` | Розблокувати користувача за адресою `@ukma.edu.ua` (тіло `{email, reason}`, `FR-013`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict (не заблоковано), 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/listings/{listing_id}/withdraw` | Зняти чуже оголошення з публікації з причиною (Адміністратор, `FR-011`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `GET` | `/api/v1/admin/listings/pending` | Черга оголошень на перевірці з причиною затримки; `skip`/`limit`, `X-Total-Count` (Адміністратор, `FR-023`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/listings/{listing_id}/approve` | Схвалити оголошення з черги: `PENDING_REVIEW` → `ACTIVE`, необов'язкова причина (Адміністратор, `FR-023`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `POST` | `/api/v1/admin/listings/{listing_id}/reject` | Відхилити оголошення з черги: `PENDING_REVIEW` → `REMOVED_BY_MODERATOR`, причина 5–500 символів (Адміністратор, `FR-023`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `GET` | `/api/v1/categories` | Отримати список активних категорій для фільтрації каталогу (`FR-012`) | 200 OK | 503 Service Unavailable |
| `GET` | `/api/v1/categories/{id}` | Отримати дані конкретної категорії за ID (`FR-012`) | 200 OK | 404 Not Found, 422, 503 Service Unavailable |
| `POST` | `/api/v1/categories` | Створити нову категорію (Адміністратор, `FR-012`) | 201 Created | 401 Unauthorized, 403 Forbidden, 409 Conflict, 422, 503 Service Unavailable |
| `PATCH` | `/api/v1/categories/{id}` | Оновити або деактивувати категорію (Адміністратор, `FR-012`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict, 422, 503 Service Unavailable |
| `POST` | `/api/v1/category-suggestions` | Створити пропозицію нової категорії (автентифікований користувач, до 3 `PENDING`, `FR-015`) | 201 Created | 401 Unauthorized, 403 Forbidden, 409 Conflict, 422, 429 Too Many Requests, 503 Service Unavailable |
| `GET` | `/api/v1/category-suggestions?status=PENDING` | Черга пропозицій категорій з `listings_count` (Адміністратор, `FR-015`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `POST` | `/api/v1/category-suggestions/{id}/approve` | Схвалити пропозицію, створити категорію й перенести активні оголошення з «Інше» (Адміністратор, `FR-015`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict, 422, 503 Service Unavailable |
| `POST` | `/api/v1/category-suggestions/{id}/reject` | Відхилити пропозицію з обов'язковою причиною 5–500 символів (Адміністратор, `FR-015`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict, 422, 503 Service Unavailable |
| `GET` | `/api/v1/auth/login` | Розпочати Microsoft Entra ID Authorization Code Flow; опційний `next` зберігає внутрішній маршрут для повернення після входу | 307 Temporary Redirect | 422 Unprocessable Entity, 502 Bad Gateway, 503 Service Unavailable |
| `GET` | `/api/v1/auth/callback` | Після успішного входу створює сесію та повертає на збережений маршрут. Після блокування перенаправляє на `/?blocked=1`, після помилки входу — на `/?auth_error=<код>` (значення `expired`, `identity` або `failed`) | 303 See Other | 422 Unprocessable Content, 503 Service Unavailable |
| `GET` | `/api/v1/auth/me` | Отримати поточного користувача | 200 OK | 401 Unauthorized, 403 Forbidden, 503 Service Unavailable |
| `PATCH` | `/api/v1/auth/me` | Змінити власне ім'я та/або контакти за замовчуванням; передані поля оновлюються, `contact: null` очищає (`FR-014`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `PUT` | `/api/v1/auth/me/avatar` | Завантажити або замінити аватарку, `multipart/form-data`, поле `file` (JPEG, PNG, WebP, HEIC/HEIF до 10 МБ; нормалізується до WebP, метадані видаляються) (`FR-014`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `DELETE` | `/api/v1/auth/me/avatar` | Видалити аватарку (`FR-014`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 503 Service Unavailable |
| `GET` | `/api/v1/users/{user_id}` | Публічний профіль для автентифікованих: лише `user_id`, `display_name`, `avatar_url`; без email, ролі й контактів (`FR-014`, `SEC-002`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `PUT` | `/api/v1/users/{seller_id}/review` | Виставити або змінити власну оцінку | 201 Created, 200 OK | 401, 403, 404, 422, 429, 503 |
| `DELETE` | `/api/v1/users/{seller_id}/review` | Видалити власну оцінку | 204 No Content | 401, 403, 404, 422, 429, 503 |
| `GET` | `/api/v1/users/{seller_id}/rating` | Публічний агрегат і власна оцінка лише її автору | 200 OK | 404, 422, 503 |
| `GET` | `/api/v1/admin/reviews` | Список оцінок зі статистикою авторів (ADMIN) | 200 OK | 401, 403, 422, 503 |
| `POST` | `/api/v1/admin/reviews/{review_id}/hide` | Приховати оцінку з причиною (ADMIN) | 200 OK | 401, 403, 404, 422, 503 |
| `POST` | `/api/v1/admin/reviews/{review_id}/restore` | Відновити оцінку (ADMIN) | 200 OK | 401, 403, 404, 422, 503 |
| `POST` | `/api/v1/listings/{listing_id}/conversation` | Почати або продовжити приватну розмову з продавцем активного оголошення (`FR-021`) | 200 OK, 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 429 Too Many Requests (`Retry-After`), 503 Service Unavailable |
| `GET` | `/api/v1/conversations` | Список розмов поточного користувача з курсором та `unread_count` (`FR-022`) | 200 OK | 401 Unauthorized, 403 Forbidden, 422, 503 Service Unavailable |
| `GET` | `/api/v1/conversations/unread-count` | Сумарна кількість непрочитаних повідомлень користувача (`FR-022`) | 200 OK | 401 Unauthorized, 403 Forbidden, 503 Service Unavailable |
| `GET` | `/api/v1/conversations/{conversation_id}/messages` | Історія та polling (`?after=`) повідомлень розмови (`FR-022`, `SEC-003`, `PERF-002`) | 200 OK | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `POST` | `/api/v1/conversations/{conversation_id}/messages` | Надіслати повідомлення в розмову, опційно з `listing_id` (`FR-022`, `SEC-003`) | 201 Created | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 429 Too Many Requests (`Retry-After`), 503 Service Unavailable |
| `POST` | `/api/v1/conversations/{conversation_id}/read` | Позначити розмову прочитаною (`FR-022`, `SEC-003`) | 204 No Content | 401 Unauthorized, 403 Forbidden, 404 Not Found, 422, 503 Service Unavailable |
| `POST` | `/api/v1/auth/logout` | Завершити локальну сесію | 204 No Content | 503 Service Unavailable |

---

## 4. Версіонування

- **Стратегія:** URI Версіонування.
- **Поточна версія:** `v1`.
- **Приклад URL:** `http://localhost:8000/api/v1/listings`
- **Обґрунтування:** URI версіонування найпростіше реалізувати в коді (через префікси роутерів `APIRouter(prefix="/api/v1")`) та найлегше тестувати клієнтам.

---

## 5. Обробка помилок

Помилки повертаються у стандартному форматі:

```json
{
  "detail": "Оголошення не знайдено"
}
```

У випадку помилок валідації (`422 Unprocessable Entity`), Pydantic автоматично генерує масив `detail` з детальним описом того, яке саме поле не пройшло валідацію:

```json
{
  "detail": [
    {
      "loc": ["body", "price"],
      "msg": "Input should be greater than or equal to 0",
      "type": "greater_than_equal"
    }
  ]
}
```

Якщо PostgreSQL недоступний (тайм-аут підключення, вичерпаний пул з'єднань, запит перевищив `statement_timeout` або обірвалось уже відкрите з'єднання), кожна операція, що звертається до БД, повертає `503 Service Unavailable` із заголовком `Retry-After: 5` і тілом без внутрішніх деталей (REL-03, `docs/reliability/reliability-report.md`). Тому `503` вказано в таблиці ендпоінтів для всіх операцій, крім `POST /api/v1/auth/logout` і `/health`, які БД не використовують:

```json
{
  "detail": "База даних тимчасово недоступна. Спробуйте за кілька секунд."
}
```

---
> ### Нотатка «Використання ШІ»
> - **Інструменти:** Gemini, OpenAI Codex.
> - **Етап:** Проєктування API, розширення контракту завантаження фотографій та збереження в ImageStorage (FR-002, TM-03, TM-08) і додавання пропозицій категорій та їх модерації (FR-015 / US-010).
> - **Що згенеровано:** Опис розділів 2.7 і 2.10 (завантаження та нормалізація фотографій, захист від decompression bomb, видалення метаданих, thumbnail, UUID ключі, TTL/квоти staged-завантажень, очищення при PATCH, квота 3 `PENDING`-пропозицій з відповіддю HTTP 429), оновлення таблиці полів і ендпоінтів (`/api/v1/category-suggestions`).
> - **Що перевірено / відкинуто вручну:** Опис звірено з кодом `ImageStorage`, `LocalImageStorage`, `CategorySuggestionService`, роутерами `POST /api/v1/listings/images`, `/api/v1/category-suggestions`, `/api/v1/listings` та згенерованим `openapi-generated.yaml`.
> - **Доповнення (Артем Солодкий, FR-001, FR-013, FR-014):** Claude (Anthropic) допоміг сформулювати зміни: Додано endpoints профілю (`PATCH /auth/me`, `PUT`/`DELETE /auth/me/avatar`, `GET /users/{id}`) і блокування (`POST /admin/users/{id}/block`, `/unblock`). Додано блокування за email (`POST /admin/users/block-by-email`, `/unblock-by-email`; адреса в тілі запиту). Звірено вручну з кодом, тестами та згенерованим OpenAPI; повний набір тестів, black, flake8 і перевірку простежуваності запущено.
> - **Доповнення (Богдан Солонина, REL-02):** Claude (Anthropic) допоміг описати коди відповіді `GET /uploads/{storage_key}`; звірено з кодом `get_uploaded_image` і тестами `tests/reliability/test_image_read_reliability.py`.
> - **Доповнення (Богдан Солонина, REL-03):** Claude (Anthropic) допоміг описати відповідь `503 Service Unavailable` при недоступній БД. Перелік ендпоінтів із `503` звірено зі згенерованим `openapi-generated.yaml`, де `503` додається автоматично лише операціям, що відкривають сесію БД.
> - **Доповнення (Євгеній Остапенко, ADR-005 / чат API):** ШІ-асистент допоміг описати розділ `2.12` та 6 ендпоінтів чату в розділі `3`. Статус-коди та схеми звірено з `src/api/routers/conversations.py`, `src/api/schemas/conversations.py` та згенерованим `openapi-generated.yaml`.
> - **Доповнення (Євгеній Остапенко, FR-001, FR-013, FR-014):** OpenAI Codex допоміг уточнити відповіді callback і видалення аватарки. Статуси звірено з `src/api/routers/auth.py` та повторно згенерованим OpenAPI.
> - **Доповнення (Євгеній Остапенко, SEC-003):** Codex (OpenAI) допоміг уточнити дані, які повертає API модерації скарг, і правила доступу до них. Опис звірено з роутером, сервісом скарг і тестом TP-055.
> - **Доповнення (FR-002, FR-003 / REL-05):** OpenAI Codex допоміг описати нормалізацію назви й контакту. Поведінку POST і PATCH перевірено регресійними API-тестами, специфікацію згенеровано з FastAPI.
