# AI Generator — план інтеграції (етап 0)

Дата: 2026-10-22. Основа: ТЗ «AI Generator» v1.0. Документ проміжний: розробка йде паралельно, фактичний стан —
у `docs/AI_GENERATOR_RELEASE_REPORT.md`.

## 1. Inventory: що вже є в репозиторії

| Сутність / механізм | Де | Статус щодо ТЗ |
|---|---|---|
| `Site` (kind `generated` / `wayback` / `wp`), `Domain`, `Server` | `apps/sites`, `apps/domains`, `apps/infra` | **EXISTS** — AI-сайт = `Site(kind=generated)` + `GenerationSpec`; нових полів у `Site` не треба |
| `BrandProfile` (бренд, ніша, ринок, locale, кольори, шрифти, `verified_business_facts`, `contacts`) | `apps/sites/models.py` | **EXISTS** — джерело «підтверджених відомостей»; ніша — enum косметики, тематика AI вводиться окремо вільним текстом |
| `ContentPlan`, `Article`, `SiteCategory` | `apps/sites/models.py` | **EXISTS**, без ревізій і локалей — AI-сторінки йдуть окремими моделями з ревізіями, наявні не чіпаємо |
| `ClaudeAccount` (зашифрований ключ, модель, Check) | `apps/ai`, Settings → Claude API | **NEEDS EXTENSION** — використовується як secret store; моделі й ціни — у налаштуваннях (`AIGEN_MODEL_PRICES`), не в коді ядра |
| Job engine (`create_job`/`run_job`, ідемпотентні кроки, `StepRetry`, heartbeat, reaper) | `apps/core/jobs.py`, `core/tasks.py` | **EXISTS** — оркестрація run'ів через нього; черга `generation` і `worker-generation` уже є в compose |
| `AuditLog` | `apps/core/models.py` | **EXISTS** — усі мутації AI Generator пишуться сюди (`kind=config/approval`) |
| `ApiQuota("claude")` | `apps/core/models.py` | **EXISTS** — місячний ліміт; бюджет run'у — окремо в spec |
| Look (seed → класи, шляхи, кольори, шрифти, макет) | `apps/builder/look.py` | **EXISTS** — лишається source of truth; AI-адаптація = site-level override лише allowlisted токенів |
| Статичний білдер (Jinja, `editorial-classic`, manifest, `validate_build`) | `apps/builder/static_builder.py` | **NEEDS EXTENSION** — новий рендер з immutable snapshot ревізій, той самий Look/шаблони; старий шлях байт-у-байт без змін |
| `Template.engine` = jinja / astro / hugo | `apps/sites/models.py` | **enum EXISTS, адаптерів Astro/Hugo НЕМАЄ** — потрібен Build interface; адаптери Astro/Hugo — NEW (етап 3) |
| Деплой: `launch_site` / `redeploy_site`, `build_and_upload`, атомарне перемикання, rollback, health | `apps/pipeline/launch.py`, `apps/deploy/services.py` | **NEEDS EXTENSION** — точка вибору білдера + approval gate; DNS/Caddy/SSH не чіпаємо |
| Прев'ю за підписаним токеном, sandbox CSP, noindex через окремий origin-шлях | `apps/api/preview.py` | **NEEDS EXTENSION** — новий тип джерела `aigen` (конкретна preview-збірка run'у) |
| Ролі: admin (superuser) / operator, доступ через проєкти | `apps/projects/access.py`, `api/permissions.py` | **EXISTS** — ролі `editor` немає; approve — окремий Django permission (див. §4) |
| Frontend: React + Mantine + TanStack Query, `NewSiteModal`, `SiteDetail` з вкладками, Settings | `frontend/src` | **NEEDS EXTENSION** — вкладка «AI Generator» у картці сайту, вибір способу в New site, сторінка Prompts |
| Wayback pipeline | `apps/wayback` | **EXISTS, не чіпаємо** |
| Медіа (бібліотека, ліцензії, стоки, генерація зображень) | — | **NEW** — `MediaAsset`, `apps/aigen/media.py`; бібліотеки зображень (Pillow) в образі немає, тож формат визначається за байтами, метадані знімаються на рівні контейнера, ресайзу немає |
| Batch API, бюджет, ledger токенів | — | **NEW** |

## 2. Матриця reuse / add / modify

| Файл | Дія | Навіщо |
|---|---|---|
| `apps/aigen/` (новий застосунок) | add | моделі, провайдер Claude, сервіси blueprint/content/QA/locale/design, пайплайн, білдер-фасад |
| `apps/aigen/migrations/0001…` | add | лише нові таблиці; seed промптів data-міграцією; reversible |
| `apps/deploy/services.py::build_and_upload` | modify (3 рядки) | AI-сайт збирається з затвердженого релізу; без затвердження — відмова |
| `apps/pipeline/launch.py::validate` | modify | для AI-сайту замість «BrandProfile approved» — «є затверджений реліз, manifest збігається» |
| `apps/api/preview.py` | modify | джерело `aigen` → каталог preview-збірки конкретного run'у |
| `apps/api/aigen.py`, `apps/api/urls.py` | add / modify | REST `/api/ai-generator/...` |
| `config/settings.py` | modify | `INSTALLED_APPS`, Celery route `apps.aigen.*` → `generation`, налаштування провайдера й цін |
| `site_templates/ai-editorial/` | add | власні `base/home/category/page.html` з hreflang/canonical/lang і locale-шляхами; `style.css` і Look-класи спільні з `editorial-classic`, який **не змінювався** (спершу планувалась guarded-правка `base.html`, від неї відмовились, щоб не ризикувати виходом наявних сайтів) |
| `frontend/src/pages/aigen/*`, `SiteDetail.tsx`, `Sites.tsx`, `App.tsx`, `api.ts` | add / modify | wizard, workbench, prompts |

## 3. Архітектура (як у ТЗ, прив'язана до коду)

```
NewSiteModal: Starter | Web Archive | AI Generator
  AI Generator → Site(kind=generated) + GenerationSpec (draft)
     → POST runs/ (idempotency key) → GenerationRun + Job "aigen_run" (черга generation)
         steps: plan → content → validate      (кожен ідемпотентний, перевіряє pause/cancel/budget)
           plan:     BlueprintService  → Claude JSON Schema → валідація схеми + бізнес-правил → SiteBlueprint
           content:  PageContentService → по сторінці × locale (sync) або Message Batches (custom_id)
           validate: QualityGate → blocker/warning на сторінці
       → draft_ready → оператор: правка (нова ревізія) / regenerate / approve сторінок і локалей
     → build-preview: SiteBuilder.build_preview(snapshot) → preview URL (sandbox, підписаний)
     → approve-release: фіксує manifest + хеші затверджених ревізій
     → deploy: наявний launch_site / redeploy_site → build_and_upload бере затверджений реліз
```

Провайдер (`apps/aigen/providers.py`): інтерфейс `complete_json`, `count_tokens`, `submit_batch`, `batch_status`,
`batch_results`; реалізації `ClaudeProvider` (Anthropic SDK) і `FakeProvider` (детермінований, для CI/стенду).
Модель і ціни не захардкоджені в ядрі: модель — з `ClaudeAccount`/spec, ціни — `settings.AIGEN_MODEL_PRICES`.

## 4. Безпечні рішення, прийняті без зупинки

1. **Approve.** Ролі `editor` немає. Затверджувати сторінки й реліз може admin або користувач із правом
   `aigen.approve_content` (видається в Django admin), і лише на сайтах, до яких має доступ. Редагувати/запускати —
   будь-хто з доступом до проєкту сайту. Промпти — лише admin.
2. **HTML від LLM не приймається.** Claude повертає типізовані блоки (heading, paragraph, list, faq, callout, cta);
   HTML рендерить наш код з екрануванням. Дизайн — лише значення allowlisted токенів (кольори `#rrggbb`, шрифти
   зі списку, варіанти макета зі списку).
3. **Факти.** У промпт ідуть лише `BrandProfile.verified_business_facts` і `contacts`; контакти/відгуки/сертифікати
   модель не вигадує (правило в промпті + QA-blocker на телефони/e-mail/адреси, яких немає в підтверджених даних).
   Сторінка контактів без підтверджених контактів — placeholder, що блокує реліз.
4. **Astro/Hugo.** Адаптерів у репозиторії немає. Build interface робиться одразу; першим реалізується наявний
   Jinja-рушій (той, яким деплояться всі сайти). Astro/Hugo-адаптери — етап 3 (потрібні node/hugo у
   ізольованому воркері без секретів).
5. **Публікація.** Нічого не публікується без release approval, який прив'язаний до хешу набору ревізій.
   Будь-яка правка після approve знімає approve сторінки й релізу.
6. **Тести без мережі.** CI і стенд — `FakeProvider`; реальний Claude викликається лише з ключем і явною дією.

## 5. Ризики

| Ризик | Пом'якшення |
|---|---|
| Наявні сайти зберуться інакше | шаблони `editorial-classic` не змінені; регресійний тест: сайт без AI-спеки запускається через `build_site` |
| Подвійні витрати при падінні воркера | idempotency key на кожен виклик (run + сторінка + locale + ревізія), ledger із унікальним ключем, batch_id зберігається до відправки результатів |
| Довгі batch'і | крок content повертає `StepRetry` (job → WAITING), polling із backoff, resume після рестарту з `batch_id` |
| Вигадані факти | правила промпту + QA-blocker + обов'язковий ручний approve |
| Брак ресурсів консолі (5 ГБ RAM) | генерація в черзі `generation` (4 процеси), ліміт паралельних run'ів у settings |

## 6. Етапи (стан на кінець сесії; деталі — у звіті)

0. Discovery, цей план — ✅
1. Моделі, провайдер, промпти з версіями, blueprint 5–100 сторінок — ✅
2. Контент, QA, ревізії, approve, regenerate — ✅
3. Build interface (Jinja), Look overrides, preview, approval gate у наявному деплої — ✅; Astro/Hugo — ⬜ (інтерфейс є, адаптери ні)
4. Мультимовність — ✅; медіатека з ліцензіями, stock і генерація — ✅ інтерфейси + fake-адаптери, реальні провайдери ⬜
5. Batch API, бюджет/ledger, квоти, черга, pause/resume/cancel, групові дії — ✅
6. UI wizard/workbench/prompts/runs, e2e, звіт — ✅
