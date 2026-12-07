# Фінальний звіт — «Барахолка НаУКМА»

**Курс:** Методи розробки програмних систем · **Команда:** Next-Gen  
**Здача:** 8 грудня 2026 · **Стан реалізації:** `main` на [`ad86905`](https://github.com/ukma-fin-ssdm-2026/Next-Gen/commit/ad869058ce7fcb5086b8d9c4050c3b6c94fc1595) (злиття PR #338)

## 1. Що зроблено

«Барахолка» — вебмаркетплейс оголошень для спільноти НаУКМА. Публічний каталог доступний гостям, а публікація оголошень, обране, контакти продавця та чат доступні після входу через Microsoft Entra ID. Клієнт написано на React і TypeScript, API — на FastAPI. Дані зберігаються у PostgreSQL. [Користувацькі історії](../docs/requirements/user-stories.md) · [Вимоги](../docs/requirements/requirements.md) · [Матриця простежуваності](../docs/requirements/rtm.md) · [Архітектура](../docs/architecture/high-level-design.md)

| Сценарій і пов’язані історії | Що реалізовано |
|---|---|
| Вхід, профіль і публікація ([US-001](../docs/requirements/user-stories.md?plain=1#L3), [US-002](../docs/requirements/user-stories.md?plain=1#L16), [US-008](../docs/requirements/user-stories.md?plain=1#L92), [US-009](../docs/requirements/user-stories.md?plain=1#L98) · `FR-001–005`, `FR-014`) | Вхід з обліковим записом НаУКМА, редагування профілю, створення оголошення з фото, редагування й зняття власного оголошення, історія публікацій. |
| Покупець і продавець ([US-003](../docs/requirements/user-stories.md?plain=1#L29), [US-005](../docs/requirements/user-stories.md?plain=1#L55), [US-006](../docs/requirements/user-stories.md?plain=1#L68), [US-007](../docs/requirements/user-stories.md?plain=1#L80), [US-014](../docs/requirements/user-stories.md?plain=1#L139), [US-015](../docs/requirements/user-stories.md?plain=1#L154), [US-017](../docs/requirements/user-stories.md?plain=1#L182), [US-018](../docs/requirements/user-stories.md?plain=1#L197) · `FR-006–010`, `FR-019`, `FR-021–022`) | Пошук, фільтри, сортування й пагінація каталогу, обране, контакти після входу, рейтинги продавців і приватний чат із відповідями та позначками прочитаного. |
| Адміністрування ([US-004](../docs/requirements/user-stories.md?plain=1#L42), [US-010](../docs/requirements/user-stories.md?plain=1#L122), [US-011](../docs/requirements/user-stories.md?plain=1#L105), [US-012](../docs/requirements/user-stories.md?plain=1#L111), [US-013](../docs/requirements/user-stories.md?plain=1#L116), [US-016](../docs/requirements/user-stories.md?plain=1#L168) · `FR-011–013`, `FR-015–018`, `FR-020`, `SEC-003`) | Модерація оголошень, користувачів, категорій та оцінок, розгляд скарг і звернень, окремі журнали дій. Для скарги в чаті адміністратор бачить знімок оскарженого повідомлення. |

Остання зміна додала вибір між двома демо-акаунтами в локальному режимі. Публічний сайт використовує звичайний вхід через Entra ID. Оплата, доставка й окремий мобільний застосунок були поза погодженим обсягом. Автоматичне очищення історії чату залишилося запланованим, а для приймального заміру каталогу ще потрібен прогін на виділеному staging. [Межі проєкту](../docs/requirements/requirements.md#припущення-та-обмеження) · [ADR чату](../docs/architecture/decisions/ADR-005-user-chat.md) · [Тест-план](../docs/validation/test-plan.md)

## 2. Як запустити й перевірити

- **Онлайн:** [«Барахолка НаУКМА»](https://baraholka-naukma.duckdns.org) · [готовність API та БД](https://baraholka-naukma.duckdns.org/health/ready) · [Swagger UI](https://ukma-fin-ssdm-2026.github.io/Next-Gen/). Readiness і Swagger повернули HTTP 200 під час перевірки 07.12.2026. Окремо не звіряли, який коміт розгорнуто на сервері.
- **Локально:** встановіть Python 3.12+, Node.js 24 і залежності за [README](../README.md#швидкий-запуск-та-перевірки-якості-коду). Завантажте змінні з `.env.development` за інструкцією в README й запустіть API командою `python -m uvicorn src.api.main:app --reload --port 8000`, а клієнт — `npm ci` і `npm run dev` у `frontend/`. Для сценаріїв зі збереженням даних запустіть PostgreSQL і міграції за інструкцією в README.
- **Акаунти демо:** за `APP_ENV=development` і `DEV_AUTH_ENABLED=true` доступні кнопки **Dev: Адміністратор** (`developer@ukma.edu.ua`) і **Dev: Звичайний користувач** (`user@ukma.edu.ua`). Для паралельних сесій відкрийте різні профілі браузера. Для онлайн-демо потрібні реальні облікові записи НаУКМА, а роль адміністратора визначається конфігурацією розгортання. [Локальний запуск і ролі](../README.md#швидкий-запуск-та-перевірки-якості-коду)
- **Демо:** відкрити каталог як гість, увійти й створити оголошення з фото, з іншого акаунта додати оголошення в обране та написати продавцю, подати скаргу на тестове повідомлення й показати її в адмінці. [Тестові дані](../docs/testing/test-data.md) · [Користувацькі сценарії](../docs/requirements/use-cases.md)

## 3. Докази якості

| Доказ | Що підтверджує |
|---|---|
| Локальні перевірки перед злиттям PR #338 (`4791a58`) | Пройшли **понад 600 тестів Python** без збоїв, **17 тестів фронтенду**, покриття `src/` — **понад 93%** за порога 85%. Повторно згенерований OpenAPI збігається з репозиторієм. |
| [Останній зелений CI `main`](https://github.com/ukma-fin-ssdm-2026/Next-Gen/actions/runs/47906235194) · [артефакт покриття](https://github.com/ukma-fin-ssdm-2026/Next-Gen/actions/runs/47906235194#artifacts) | Прогін CI #685 для `ad86905` (злиття PR #338) завершився успішно: тести, перевірка міграцій PostgreSQL 16 і тести надійності. PR #338 також пройшов Quality Gate SonarQube Cloud. |
| [Статичний аналіз](../docs/code-quality/static-analysis.md) · [Тест-план](../docs/validation/test-plan.md) · [Огляди](../docs/validation/review-log.md) | Результати Bandit, ручна перевірка доступу до контактів продавця (`SA-01`, виправлено й покрито регресійним тестом), сценарії приймання й огляд ШІ-коду. |
| [SonarQube Cloud до/після](../docs/refactoring/sonarcloud-report.md) | Code Smells **29 → 0**, оцінка безпеки **C → A**, дублювання **16,3% → 0,2%** у зафіксованих зрізах. Звіт пояснює вплив виключення згенерованого покриття та виправлень. |
| [Тег SemVer `v1.1.0`](https://github.com/ukma-fin-ssdm-2026/Next-Gen/tree/v1.1.0) · [CHANGELOG](../CHANGELOG.md) | Позначений реліз Lab 8. Зміни після тега, включно з локальним вибором демо-акаунтів, ще потребують фінального релізного тега. |
| [Звіт про надійність](../docs/reliability/reliability-report.md) · [Прогін PostgreSQL у CI для `ad86905`](https://github.com/ukma-fin-ssdm-2026/Next-Gen/actions/runs/47906235194/job/146931397998) | Після аварійного перезапуску PostgreSQL усі **3/3** підтверджені записи повернулися в межах ліміту 300 с (REL-001, крок CI пройшов). [Резервне копіювання й відновлення](../docs/operations/backup-restore.md). |
| [Звіт DORA](../docs/ci-cd/dora-summary.md) · [Публікація образу для `ad86905`](https://github.com/ukma-fin-ssdm-2026/Next-Gen/actions/runs/47907884781) | Історія доставки змін через CI та окрема публікація образу, прив’язаного до SHA, у GHCR. |

## 4. Відомі обмеження й наступні кроки

- **Швидкодія браузера.** Smoke підтвердив пагінацію на PostgreSQL. Браузерний `PERF-001` із 50 одночасними відкриттями й порогом `p95 ≤ 300 мс` поки не підтверджено. Попередні заміри перевищували поріг. Наступний крок — відтворюваний прогін `TP-N03` на виділеному staging. [Результати замірів](../docs/validation/test-plan.md#перевірка-продуктивності-каталогу)
- **Сесії та приватність.** Серверні сесії в пам’яті втрачаються після перезапуску API. Доступ до чату обмежено серверними перевірками, а текст повідомлень і знімки в скаргах зберігаються в PostgreSQL у читабельному вигляді для облікових записів із відповідним доступом до БД. Далі потрібні спільне сховище сесій перед масштабуванням і політика зберігання та очищення даних чату. [ADR входу](../docs/architecture/decisions/ADR-003-auth-mechanism.md) · [ADR чату](../docs/architecture/decisions/ADR-005-user-chat.md)

## 5. Хто що зробив

- **Артем Солодкий** — основна частина React-фронтенду й адмін-панелі, вхід через Entra ID, профіль і блокування користувачів, розширення чату й модерації, локальний вибір демо-акаунтів. [#211](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/211) · [#215](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/215) · [#202](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/202) · [#308](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/308) · [#338](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/338)
- **Богдан Солонина** — ядро чату (доменна модель, сховище PostgreSQL і `ConversationService` із серіалізацією записів і лімітами), обране, захищений контакт продавця та зняття оголошення адміністратором із записом в аудит. Також надійність (тайм-аути БД і 503, вузька обробка помилок фото), CI (Bandit, поріг покриття 85%, швидкі тести на PR і PostgreSQL після злиття), єдина версія з CHANGELOG, RTM і аналіз DORA. [#303](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/303) · [#302](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/302) · [#197](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/197) · [#209](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/209) · [#210](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/210) · [#286](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/286) · [#288](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/288) · [#317](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/317) · [#253](https://github.com/ukma-fin-ssdm-2026/Next-Gen/pull/253)
- **Даніїл Чернявський** —
- **Євгеній Остапенко** —

> ### Нотатка «Використання ШІ»
> - **Інструменти:** Codex (OpenAI), Claude (Anthropic).
> - **Етап:** складання фінального звіту й перевірка його тверджень.
> - **Що згенеровано:** Codex — чернетка структури, таблиць і посилань звіту; Claude — звірка звіту з вимогами курсу, кодом, документами та GitHub і правки за її результатами (стан коду, посилання на CI, кількість тестів, ця нотатка); чернетка рядка Богдана в розділі 5 за списком його PR (перевірив Богдан).
> - **Що перевірено / відкинуто вручну:** покриття й кількість тестів — локальним прогоном; посилання на CI, PR і перевірки — відкриттям на GitHub; внесок Артема — за комітами й PR; обмеження — за кодом, тест-планом і ADR. Правила роботи з ШІ зафіксовано в [командному статуті, §8](../TeamCharter.md#8-використання-ші).
