# AI Generator — звіт про реалізацію

Дата: 2026-10-22. Основа: ТЗ «AI Generator» v1.0. План інтеграції: `docs/AI_GENERATOR_IMPLEMENTATION_PLAN.md`.
Робоча копія `/home/developer/pbnify` (main `b11656d` + незакомічені зміни). **Не закомічено, не задеплоєно.**
Production не чіпав: ні деплою, ні звернень до prod-БД, ні реальних викликів Claude API.

## Вердикт

Робочий **vertical slice і більша частина 12 рішень**:
- Create Site → AI Generator → wizard → blueprint → сторінки (кілька мов) → QA → правка з ревізіями й diff → approve сторінок → preview → release approval → **наявний** `launch_site` / `redeploy_site` → сайт живий (fake-сервер).
- Масові задачі, бюджет і ledger, промпти з версіями, медіатека з ліцензіями.

Перевірено:
- pytest **436 passed** на Caddy 2.11.7 і на 2.8.4 (з них 51 новий тест AI Generator);
- браузер **5/5** e2e AI Generator двічі поспіль на тому самому стенді;
- **13/13** наявних e2e після змін;
- ruff, tsc і vite build чисті.

Не реалізовано:
- адаптери **Astro/Hugo** (є лише спільний Build interface);
- **реальні** провайдери stock і генерації зображень (є інтерфейс і fake-адаптери);
- ресайз зображень і антивірусна перевірка;
- retention/TTL;
- навантажувальний тест.

Реальний Claude API **NOT TESTED**: немає дозволу на платні виклики. `ClaudeProvider` перевірено на справжньому SDK із підміненим HTTP-транспортом.

## 12 рішень ТЗ: стан

| № | Рішення | Стан | Де |
|---|---|---|---|
| 1 | Гібрид: Claude дає план/тексти/дизайн-специфікацію, верстка — з контрольованих шаблонів | ✅ | `apps/aigen/validation.py` (схеми), `builder.py`, `site_templates/ai-editorial/` |
| 2 | Astro/Hugo через спільний Build interface | 🟡 інтерфейс + Jinja-адаптер; Astro/Hugo відмовляють з поясненням | `builder.py::BUILDERS` |
| 3 | Тематика вручну | ✅ поле `topic`, у домену не береться | `GenerationSpec.topic`, wizard |
| 4 | Типізовані артефакти, без shell/HTML від LLM | ✅ JSON Schema + блоки, HTML рендерить наш код з екрануванням | `CONTENT_SCHEMA`, `render_blocks` |
| 5 | 5–100 сторінок, підрахунок локалізованих URL | ✅ | `validate_spec`, `check_blueprint`, wizard «Structure» |
| 6 | Look: вибір + AI-адаптація лише allowlisted токенів | ✅ базовий Look не мутує (тест) | `TOKENS`, `styled_look`, `LookAdaptation` |
| 7 | Медіа: бібліотека, ліцензовані стоки, генерація з підтвердженням прав | 🟡 бібліотека й правила прав ✅; stock/генерація — інтерфейс + fake | `models.MediaAsset`, `media.py` |
| 8 | Кілька мов: переклади, hreflang, маршрути, окремий approve | ✅ | `page_paths`, `ai-editorial/base.html`, `release_manifest` |
| 9 | Preview → ручне затвердження, без публікації чернетки | ✅ | `build_preview`, `approve_release`, gate у `launch.validate` і `build_and_upload` |
| 10 | Масові задачі: Celery, throttling, квоти, бюджет, retry, pause/resume/cancel | ✅ | `services.guard`, `wait_for_a_slot`, `bulk.py` |
| 11 | Правки, часткова регенерація, immutability, revision history | ✅ | `PageRevision`, `edit_page`, `regenerate` |
| 12 | Промпти в адмінці: версії, тест, rollback, audit | ✅ | `PromptVersion`, `/ai-prompts` |

## Що реалізовано

### Backend (`apps/aigen`, новий застосунок)
- **Моделі**:
  - `PromptPreset`, `PromptVersion` (immutable, checksum, publish/retire);
  - `GenerationSpec`, `GenerationRun` (snapshot, машина станів із ТЗ, guarded `transition`, idempotency key, токени й вартість, `batch_id`, retry count);
  - `SiteBlueprint` (версії), `GeneratedPage` (logical_id × locale), `PageRevision` (immutable, content hash);
  - `EditorialApproval` (прив'язаний до ревізії або релізу та хешу), `LookAdaptation`;
  - `SiteRelease` (manifest + хеші файлів), `UsageRecord` (ledger з унікальним ключем і збереженою відповіддю);
  - `MediaAsset`.
- **Провайдер** (`providers.py`): інтерфейс `complete_json / count_tokens / submit_batch / batch_status / batch_results / cancel_batch`.
  - `ClaudeProvider` (Anthropic SDK):
    - structured output `output_config.format: json_schema` і `effort`;
    - стабільний system з `cache_control`;
    - server-side `fallbacks: "default"` для синхронних викликів (у Batches його немає, бо API його не приймає);
    - класифікація помилок: 429 (з Retry-After), 5xx/529 і мережа/таймаут — transient; 4xx — permanent;
    - спільний cooldown родини `claude` у Redis замість circuit breaker;
    - кожен виклик бере токен зі спільного ліміту `RATE_LIMIT_CLAUDE`.
  - `FakeProvider` — детермінований, зі скриптованими збоями.
  - Модель і ціни задаються налаштуваннями (`AIGEN_MODEL_PRICES`, `AIGEN_MODEL_PRICES_JSON`), а не в коді ядра.
- **Пайплайн** `aigen_run` на наявному job engine (черга `generation`): `plan → design → content → validate`. Кожен крок:
  - на початку перевіряє `cancel`, `pause`, бюджет run'у і місячну квоту `ApiQuota("claude")`;
  - пише кожен виклик у ledger з ключем `run:page:attempt:revisions` разом із відповіддю, тож після падіння воркера оплачена відповідь береться з ledger, а не купується вдруге (тест).
- **Blueprint**: схема + бізнес-правила (рівно N сторінок, склад за типами, унікальні id/slug, категорії, навігація, обов'язкові about/legal). Невалідний план має до `AIGEN_REPAIR_ATTEMPTS` спроб ремонту (Claude отримує список проблем), далі статус `awaiting_blueprint_review` і редагування в UI. Опційний ручний review плану перед текстами.
- **Сторінки**: `sync` (по одній) або **Message Batches**:
  - результати зіставляються за `custom_id` у будь-якому порядку;
  - частковий збій ретраїться наступним batch'ем;
  - спроби обмежені `AIGEN_PAGE_ATTEMPTS`;
  - polling через `StepRetry`, resume після рестарту з `batch_id`.

  Переклади пишуться з прийнятого джерела основною мовою. Постійна помилка на одній сторінці не валить run.
- **Slug**: NFC, транслітерація (укр. КМУ-2010, рос., латинські ł/ø/æ/ß…), унікальність у межах locale, зарезервовані шляхи (`media`, `assets`, `sitemap.xml`…, коди локалей), детерміновані `-2`, `-3`.
- **QualityGate** (`qa.py`): blocker або warning. Нічого не обходиться мовчки.

  | Severity | Що перевіряється |
  |---|---|
  | blocker | схема; порожня сторінка; телефон/e-mail поза підтвердженими контактами; заборонені твердження; contact-сторінка без підтверджених контактів; CTA на неіснуючу сторінку; зображення без alt або без доведених прав |
  | warning | медичні/«гарантовані» формулювання; `needs_source`; мова (кирилиця/латиниця); довжини title/meta; ієрархія заголовків; дублікати (shingles); URL у тексті |
- **Редакційні дії**:
  - правка = нова ревізія з optimistic lock (`base_revision`);
  - regenerate окремим job'ом (дубль відхиляється);
  - approve конкретних revision id (тільки поточних, перевірених QA, без blocker'ів);
  - reject;
  - будь-яка правка знімає approve і переводить зібраний або затверджений реліз у `superseded`.
- **Реліз**:
  - `build_preview` збирає immutable набір поточних ревізій. Локаль без головної сторінки й сторінки з blocker'ами не потрапляють у збірку і перелічені в `excluded`, а hreflang є лише на опубліковані відповідники.
  - `approve_release` вимагає хеш, який бачив затверджувач, approve кожної сторінки саме на цій ревізії, відсутність проблем збірки й чинні права на зображення.
  - `deploy` віддає реліз у **наявні** `launch_site` / `redeploy_site`. Їхній `build_and_upload` для AI-сайту перезбирає затверджений реліз, **звіряє файли з preview байт-у-байт** і ще раз перевіряє права на зображення. На активації реліз отримує `deployed`, а сторінки `published`.
- **Білдер** (`builder.py`): нормалізований вхід → артефакт з manifest. Детермінований (дата фіксується в manifest), шаблони `ai-editorial`, Look сайту, sitemap, robots, 404, favicon, CSS. Зображення копіюються в `/media/<sha>`, а їхні хеші входять у manifest.
- **Медіа** (`media.py`):
  - формат визначається за байтами (JPEG/PNG/WebP/GIF), SVG і HTML відхиляються;
  - метадані знімаються (APP1–APP15 і коментарі JPEG, `tEXt/iTXt/zTXt/eXIf/tIME` PNG, `EXIF/XMP` WebP);
  - ліміт 5 МБ і 8000 px; зберігання за SHA-256;
  - правила прав: approve має право `approve_content`; CC BY потребує атрибуції; stock і «інше» потребують proof URL; ліцензія може спливти; дозволені домени; згенероване зображення не може показувати реальних людей чи продукти інших брендів;
  - зміна ліцензійних полів знімає підтвердження.
- **Масові операції** (`bulk.py`):
  - CSV-імпорт специфікацій (dry-run; файл з помилкою нічого не змінює; лише свої generated-сайти);
  - груповий кошторис із залишком місячного бюджету;
  - груповий старт з idempotency key;
  - pause/resume/cancel для явного списку run'ів.

  Квоти: `AIGEN_MAX_ACTIVE_RUNS` (черга FIFO), `AIGEN_RUNS_PER_SITE_PER_DAY`, `ApiQuota("claude")`.
- **Інтеграція з наявним кодом** (мінімальні правки):
  - `deploy/services.py` (3 рядки: вибір білдера, хук активації);
  - `pipeline/launch.py::validate` (для AI-сайту — затверджений реліз замість BrandProfile approve);
  - `api/preview.py` (джерело `aigen` і `X-Robots-Tag: noindex` для всіх прев'ю);
  - `config/settings.py`; `api/urls.py`.

### API (`/api/ai-generator/…`, `apps/api/aigen.py`)
Усі об'єкти доступні лише через сайти, які бачить користувач (`sites_for`); промпти — лише admin. Помилки повертаються як 400/403/503 з читабельним `detail` і `errors` по полях, без 500.

| Група | Маршрути |
|---|---|
| Сайт | `meta/`; `sites/` (список AI-сайтів); `sites/<id>/spec/` (GET/PUT); `sites/<id>/estimate/`; `sites/<id>/runs/` (idempotency key) |
| Run | `runs/` (черга з фільтром і місячною витратою); `runs/<id>/`; `runs/<id>/blueprint/`; `runs/<id>/usage/`; `runs/<id>/{pause,resume,cancel,continue,build-preview,deploy,approve-pages}/` |
| Сторінки й релізи | `pages/<id>/` (GET/PATCH); `pages/<id>/{regenerate,approve,reject}/`; `releases/<id>/`; `releases/<id>/approve/` |
| Медіа | `sites/<id>/media/` (GET/POST); `sites/<id>/media/stock/`; `sites/<id>/media/generate/`; `media/<id>/` (GET/PATCH); `media/<id>/file/`; `media/<id>/{approve,reject}/` |
| Масові операції | `bulk/import/`; `bulk/start/`; `bulk/runs/` |
| Промпти (admin) | `prompts/`; `prompts/<id>/versions/` (GET/POST, `from_version` для rollback); `prompts/<id>/versions/<v>/publish/`; `prompts/<id>/test/` |

Кожен маршрут має правило в `tests/test_isolation.py`. Оператор не бачить і не змінює чужих spec/run/page/release/media (перевірено на реальних об'єктах Боба).

### UI
- **New site**: «How the site is made» — `AI Generator` (за замовчуванням) / Starter pages / Web Archive / WordPress. Для AI сторінка відкривається одразу на вкладці AI Generator.
- **Вкладка AI Generator** у картці сайту:
  - wizard у 7 кроків: Basics (тема вручну, аудиторія, політика, заборонені твердження) → Locales (BCP 47, приклади URL) → Structure (логічні сторінки й кількість URL, склад за типами, review плану) → Design (Look, Astro/Hugo позначені як наступний етап, токени, прев'ю desktop/mobile) → Media (медіатека) → AI (модель, режим, довжина, тон, поріг QA, бюджет) → Review & Run (кошторис з позначкою «estimate», далі **Generate draft**, а не Publish);
  - workbench: статус і прогрес, витрата/ліміт, токени й кеш, pause/resume/cancel, підняття ліміту при `paused_budget`, review/редагування плану;
  - сторінки таблицею «логічна сторінка × локаль» зі статусом і QA;
  - drawer сторінки: прев'ю desktop/mobile, редактор блоків і зображень, diff ревізій (CodeMirror merge), approve/reject/regenerate;
  - релізи: preview, excluded, проблеми, хеш, approve з чекбоксом «я відкрив preview», deploy і результат deploy-job'а;
  - медіатека.
- **AI Generator** (меню): черга run'ів із фільтром і груповими діями; «Many sites» (CSV → Check → Save, вибір сайтів → Estimate → Generate drafts).
- **AI prompts** (admin): версії, перегляд, diff, нова версія з будь-якої (rollback), Test на fixture (з вартістю), Publish.

## Міграції
`apps/aigen/migrations/0001_initial`, `0002_seed_prompts` (промпти v1, published; reversible), `0003_media_assets`.
- Лише нові таблиці; наявні таблиці й дані не змінюються.
- `migrate` → `migrate aigen zero` → `migrate` на SQLite: OK; `makemigrations --check`: No changes.
- **На PostgreSQL / копії prod: NOT TESTED**.

## Тести і прогони

| Що | Команда | Результат |
|---|---|---|
| pytest, усі тести, Caddy 2.11.7 | `CADDY_BIN=…/caddy211/caddy .venv/bin/python -m pytest -W error::FutureWarning` | **436 passed** |
| pytest, усі тести, Caddy 2.8.4 | `CADDY_BIN=…/caddy/caddy …` | **436 passed** |
| з них AI Generator | `pytest tests/test_aigen.py` | 51 passed |
| ізоляція маршрутів | `pytest tests/test_isolation.py` | 4 passed (усі нові маршрути з правилами) |
| ruff | `ruff check apps tests e2e` | All checks passed |
| TypeScript / Vite | `npx tsc -b --noEmit && npm run build` | 0 помилок, built |
| e2e AI Generator (Chromium) | `pytest e2e/test_ai_generator.py` на стенді `:18767` | **5 passed**, двічі поспіль на тому самому стенді |
| e2e наявні (Crawler Access, Sites) | `pytest e2e/test_crawler_access.py e2e/test_sites.py` на `:18766` | **13 passed** |

Покриття за пунктами розділу 15 ТЗ:

| Пункт | Що перевірено | Стан |
|---|---|---|
| 1. Regression | Сайт без AI-спеки йде через `build_site`; Wayback не змінювався; `editorial-classic` не змінювався; 385 наявних тестів зелені | PASS |
| 2. Schema | 4/101 відхилено, 5/100 прийнято; дубль локалі, не-BCP 47, склад, legal/about; колізії slug; невалідний blueprint → ремонт → review | PASS |
| 3. Claude | FakeProvider: валідні/невалідні відповіді, 429 → WAITING → resume без подвійної оплати, permanent error, падіння після виклику → відповідь з ledger, batch не по порядку з частковим збоєм, облік токенів і вартості. **Справжній `ClaudeProvider` на справжньому SDK із mock-транспортом**: тіло запиту (structured output, cache_control, fallbacks, без temperature/thinking), usage, 429 з Retry-After і cooldown, 529, 400, timeout, batch create / status / results (out of order, errored, expired) | PASS (реальний API: NOT TESTED) |
| 4. Look | Allowlist, відмова CSS/JS/URL у токенах, контраст, токени Claude з ін'єкцією відкидаються, базовий Look не мутує | PASS |
| 5. Multilingual | Шляхи `/en-us/`, `lang`, canonical, hreflang + x-default, відсутній переклад без hreflang, вилучення локалі без головної | PASS |
| 6. Media | Розпізнавання за байтами, SVG/HTML відхилено, EXIF/текст знято, правила прав, alt обов'язковий, права повторно перевіряються на approve і deploy (спливла ліцензія → deploy FAILED), API upload / stock / generate | PASS (реальні провайдери: NOT TESTED) |
| 7. Editorial | Немає деплою до approve (launch і API), правка знімає approve і реліз, approve лише з правом, реліз = затверджені ревізії, збірка ≠ preview → відмова | PASS |
| 8. Concurrency | Подвійний regenerate, падіння воркера, той самий idempotency key, вичерпання бюджету й місячної квоти, pause/resume/cancel, cancel під час batch, черга при ліміті паралельності | PASS |
| 9. Build | Повнота (index/404/robots/sitemap/css), екранування, детермінованість, контракт-тест Astro/Hugo | PASS (Jinja); Astro/Hugo: NOT IMPLEMENTED |
| 10. Integration | API: spec → кошторис → run → правка → approve → preview (sandbox, noindex, переписані шляхи) → release approve → deploy → `deployed`, файли на сервері = approved. Staging з тестовим доменом не проганявся (немає дозволу) | PASS (fake), staging: NOT TESTED |
| 11. UI | Playwright: створення сайту, wizard, генерація, правка + diff, approve, preview з hreflang, release approve, deploy; промпти (test/publish/rollback); оператор без права; CSV/bulk/черга/групове скасування; медіатека, права, зображення на сторінці | PASS |
| 12. Scale | Ліміт паралельності й FIFO перевірено тестом. **Навантажувальний тест не проводився**, тож про пропускну здатність (наприклад, 50 сайтів на день) нічого не стверджується | NOT TESTED |

Знайдено й виправлено під час розробки (з регресійними тестами):
1. Постійна помилка однієї сторінки валила весь run → тепер помилка лише цієї сторінки.
2. Транзієнтна помилка запиту в batch повторювалася нескінченно → тепер рахується як спроба.
3. Історія ревізій у drawer не оновлювалась після збереження.
4. UI показував «Deploy started» для job'а, що впав → тепер видно статус і помилку job'а з посиланням.
5. Відповіді з помилками полів мали `detail: null` → тепер читабельний рядок.

## Dry-run
- **Кошторис** (`estimate`) рахує токени через `count_tokens` (або наближено, якщо ключа немає), позначає результат як «estimate» і порівнює з лімітом run'у та місячною квотою. Груповий кошторис робиться до старту.
- **FakeProvider** проганяє весь цикл без мережі (`AIGEN_PROVIDER=fake`); у UI тоді видно банер «Test mode».
- **Тест промпту** (`prompts/<id>/test/`) запускає версію на fixture без збереження чого-небудь, крім рядка в ledger.

## Свідомі рішення й обмеження

| Тема | Рішення / обмеження |
|---|---|
| Роль editor | Окремої ролі немає. Approve робить admin або користувач із Django-правом `aigen.approve_content` (видається в Django admin) |
| Шаблони | `editorial-classic` не змінено; AI-сайти рендерить окремий набір `ai-editorial` (спільні `style.css` і Look-класи) |
| Зображення в ревізії | Зображення входять у зміст ревізії (`content.media`), тому додавання картинки створює нову ревізію й знімає approve. Окремої таблиці `MediaAssignment` немає: призначення immutable разом з ревізією |
| Prompt caching | `cache_control` стоїть на system, але поточні system-промпти **коротші за мінімальний кешований префікс** (≈1–4 тис. токенів залежно від моделі), тож кеш, імовірно, не спрацює. Наступний крок: перенести стабільний контекст run'у (spec, факти, план) у кешований префікс і перевірити `cache_read_input_tokens` на реальних викликах |
| Ізоляція збірки | Jinja-збірка йде у воркері `generation` без виконання стороннього коду. Ізольований контейнер без секретів потрібен для Astro/Hugo і ще не зроблений |
| Медіа | Немає ресайзу й оптимізації (в образі немає бібліотеки зображень) і антивірусної перевірки; захист — сигнатура формату, ліміт розміру, зняття метаданих, `nosniff` і sandbox CSP при віддачі |
| Retention | TTL для preview-збірок і прибирання осиротілих чернеток не зроблені; ledger зберігається без секретів |
| Circuit breaker | Замінено спільним cooldown у Redis (`ratelimit.set_cooldown("claude")`) після 429/5xx |
| Ціни | `AIGEN_MODEL_PRICES` — оцінка для кошторису й ledger, не рахунок; рядки ledger позначені `cost_is_estimate` |

## Ризики
1. **Перший реальний прогін на Claude** може показати розбіжності з fake (якість JSON, довжина, відмови). Безпечний старт: тестовий сайт, 5 сторінок, одна мова, ліміт $1–2, `review_blueprint` увімкнено.
2. **Batch, відправлений перед падінням воркера**, але не збережений у `run.batch_id`, може загубитися разом із витраченими токенами (вікно в один SQL-запит). Задокументовано.
3. **Детермінованість збірки між версіями коду.** Якщо між approve і deploy змінились шаблони або Look, deploy відмовить («differs from the approved preview»). Це навмисно, але після оновлення коду потрібен повторний preview і approve.
4. **Ресурси консолі** (5 ГБ RAM): генерація йде в `worker-generation` (4 процеси); `AIGEN_MAX_ACTIVE_RUNS=4` за замовчуванням.

## Що потрібно для production
1. Commit і review змін; деплой консолі (міграції `aigen` 0001–0003 застосуються сервісом `migrate`).
2. Перевірити міграції на копії prod-БД (PostgreSQL).
3. Ключ Claude уже в Settings → Claude API. Встановити місячний бюджет `claude` у Costs і за потреби `AIGEN_MODEL_PRICES_JSON`.
4. Видати право `aigen.approve_content` редакторам у Django admin.
5. Пробний запуск на тестовому сайті з реальним Claude — після окремого дозволу на витрати.

## Наступні етапи
1. Адаптери Astro і Hugo в ізольованому контейнері + контракт-тести на однаковий manifest.
2. Реальні stock-провайдер і генерація зображень (ключі, ліцензійні умови), ресайз/WebP, антивірус.
3. Кешований префікс промптів і замір `cache_read_input_tokens`.
4. TTL для preview і прибирання чернеток; архівування ledger.
5. Навантажувальний тест (кілька десятків паралельних run'ів у batch-режимі) перед будь-якими твердженнями про пропускну здатність.

## Змінені й нові файли
- **Нові:**
  - `apps/aigen/` (models, validation, providers, prompts, qa, builder, services, bulk, media, apps, migrations 0001–0003);
  - `apps/api/aigen.py`; `site_templates/ai-editorial/`;
  - `frontend/src/pages/aigen/` (shared, Wizard, Workbench, PageDrawer, Media, RunsPage, Prompts, index);
  - `tests/test_aigen.py`; `e2e/test_ai_generator.py`;
  - `docs/AI_GENERATOR_IMPLEMENTATION_PLAN.md`; цей звіт.
- **Змінені:** `apps/api/preview.py`, `apps/api/urls.py`, `apps/deploy/services.py`, `apps/pipeline/launch.py`, `config/settings.py`, `frontend/src/App.tsx`, `frontend/src/api.ts`, `frontend/src/pages/SiteDetail.tsx`, `frontend/src/pages/Sites.tsx`, `tests/test_isolation.py`.

## Стенд
`:18767` у scratchpad (SQLite, fake-провайдери, `AIGEN_PROVIDER=fake`, `AIGEN_STOCK_PROVIDER=fake`, `AIGEN_IMAGE_PROVIDER=fake`). Користувачі:
- `aiadmin` — admin;
- `aieditor` — з правом approve;
- `aiop` — оператор.

Сайти `kava.test`, `chai.test`, `sik.test`. Стенд зупинено; підняти знову: `reset.sh` поруч зі стендом. Стенд іншого інженера (`:18765`) не чіпав.
