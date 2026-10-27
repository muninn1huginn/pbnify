# AI Visual Site Editor — план реалізації

ТЗ: «PBNify — AI Visual Site Editor v2.0» і уточнення замовника (2026-10-27). Стан і результати перевірок —
[`AI_VISUAL_EDITOR_RELEASE_REPORT.md`](AI_VISUAL_EDITOR_RELEASE_REPORT.md).

## 1. Що є в репозиторії (розвідка)

| Що | Де | Висновок |
|---|---|---|
| Сайти, типи | `apps/sites/models.Site.kind`: `generated` (шаблон або AI Generator), `wayback`, `migrated` | три різні формати |
| AI-сторінка | `aigen.PageRevision.content`: `title`, `summary`, `meta_description`, `slug`, `blocks[]`, `claims`, `media[]` | **типізовані блоки** — придатна модель |
| Типи блоків | `aigen.validation.BLOCK_TYPES`: heading, paragraph, list, faq, callout, cta, quote | плоский список, без вкладеності |
| Рендерер | `aigen.builder.render_blocks` → Jinja-шаблони `site_templates/ai-editorial` | блок → 1..n елементів, без обгорток |
| Дизайн | `builder.look.Look` (детерміновані варіації з `look_seed`) + токени AI-сайту (`aigen.builder.styled_look`: кольори, шрифти, радіус, max_width, font_size, line_height, heading_weight, header, footer…) + `custom_css` Claude | є дизайн-токени рівня сайту |
| Ревізії | `aigen.edit_page` (оптимістичний lock `base_revision`, QA, аудит), `PageRevision` | **повторно використовуємо** |
| Історія, restore, publish | `apps/cms` (`AiSource`), `apps/api/content.py` | **повторно використовуємо** |
| Preview | `apps/api/preview.py` (підписаний токен, `CSP: sandbox`), `AiSource._preview` (збірка наступного релізу) | розширюємо: canvas |
| Деплой | реліз AI-сайту: затвердження → збірка → перевірка проти Preview → deploy | без змін |
| CSP сайтів | `apps/deploy/caddy.py`: AI-сайти — `strict` (`script-src 'self'; style-src 'self'`: **без inline-стилів**) | стилі блоків — лише у файлі CSS сайту |
| Відновлені / мігровані | довільний HTML, редагується лише текстова область (`apps/cms/restored.py`) | обмежена підтримка |

### Джерело істини моделі блоку

Повний набір полів (`text, level, items, qa, href` у кожного блоку) вимагає лише **JSON-схема відповіді Claude**
(`aigen.validation.PAGE_SCHEMA`), бо structured output не має «необов'язкових» полів. Рендерер читає лише поля свого
типу, `check_content` їх не вимагає, а Content-редактор зберігає мінімальні блоки (`cms.blocks.from_html`). Отже
це **не контракт**: у базі є обидві форми. Редактор приймає обидві (значення перевіряються за типом), а нові блоки
створює лише з полями свого типу.

## 2. Матриця

| | Що |
|---|---|
| **EXISTS / REUSE** | `aigen.edit_page` (ревізія, lock, QA, аудит); `AiSource` (сторінки, історія, restore, publish, Preview); `render_blocks`; Look і токени; Preview-токени; RBAC `sites_for`; e2e-стенд |
| **EXTEND** | блок: `id`, `style` (зберігаються в ревізії, перевіряються `check_content`); `render_blocks(editor=)`; CSS сайту + стилі блоків; `AiSource._preview(editor=)`; Preview-тип `canvas`; Content-редактор переносить `id/style` (`cms.blocks.carry_visual`) |
| **NEW** | `apps/builder/blockstyle.py` (allowlist властивостей, валідатори значень, каскад брейкпоінтів, CSS, ID); `apps/visualeditor` (документ v1, сервіси); `apps/api/visualeditor.py`; workspace `frontend/src/pages/visual` |
| **UNSUPPORTED (зараз)** | візуальне редагування відновлених і мігрованих сайтів (власний HTML/CSS/JS); довільний CSS; JS-інтеракції; CMS-колекції; real-time collaboration |

## 3. Класи сайтів (розділ 1.1 ТЗ)

| Клас | Сайти | Що доступно |
|---|---|---|
| **Native editable** | AI Generator | Visual Editor: canvas, блоки, стилі з брейкпоінтами, ревізії |
| **Limited** | Wayback, міграція | Content (текстова область, title, description) і AI Editor; Visual Editor пояснює чому і веде в Content |
| **Unsupported** | шаблонні `generated` без AI Generator | нічого редагувати; Visual Editor каже це |

Конвертації довільного HTML у блоки немає й не буде без окремого рішення: це втрата CSS/JS/адаптивності оригіналу.

## 4. Рушій: власний canvas, не GrapesJS — перевірені конфлікти

GrapesJS 0.23.8 (BSD-3-Clause, npm: 12,5 МБ розпакованим). Перевірено на нашій архітектурі:

1. **Модель збереження.** GrapesJS зберігає власний project JSON (дерево компонентів + CSS-правила) і експортує
   HTML/CSS. Наш авторитетний формат — типізовані блоки, з яких білдер робить сайт, і з ними пов'язані QA,
   затвердження релізу й перевірка деплою проти Preview. GrapesJS потребував би або другого сховища (ТЗ це
   забороняє), або двосторонніх парсерів «блоки ↔ компоненти» для кожного типу.
2. **Canvas і безпека.** Canvas GrapesJS — iframe того ж origin, де працюють його скрипти й слухачі подій. Ми
   перевірили в Chromium (e2e): у документі з `sandbox` без `allow-scripts` справжні події користувача **не
   доходять** навіть до слухачів, повішених батьківським документом (синтетичні — доходять). Тобто GrapesJS
   вимагає canvas, у якому виконуються скрипти, на origin консолі. Для сторінок із чужим JS (відновлені сайти) це
   доступ до сесії оператора.
3. **Стилі.** Style Manager GrapesJS пише довільні CSS-правила на `#id`/класи. AI-сайти віддаються з
   `style-src 'self'` (без inline), а кожне значення мусить проходити allowlist (інакше CSS-ін'єкція в усі
   сторінки сайту). Довелося б обмежувати Style Manager до нашого allowlist і переписувати його вивід.
4. **Розмір і стек.** +~1 МБ JS до консолі на Mantine/React, окремий UI-стек, якого в проєкті немає.

Власний canvas: сторінку рендерить **той самий білдер** (режим editor: обгортка `data-ve` на блок), iframe
віддається з `CSP: sandbox allow-same-origin; script-src 'none'` — у ньому нічого не виконується, а консоль має
доступ до DOM. Подіями керує прозорий шар над canvas (`elementFromPoint` з урахуванням zoom). Стан — у
структурованій моделі документа (React), canvas лише відображає її: блоки патчаться по одному HTML-ом із сервера
(`/render`), стилі — живим `<style>`.

## 5. Модель документа (schema_version 1)

```
{schema_version, title, description, summary, blocks: [{id, type, …поля типу, style?}]}
```

- **ID**: `b` + 6–12 `[0-9a-z]`. Блок без ID отримує детермінований (`sha256(revision:index)`), тож сторінка
  відкривається з тими самими ID, а після збереження вони постійні. Додавання/переміщення/undo не змінюють ID
  інших блоків; дублікат отримує новий.
- **Стиль**: `{base|tablet|mobile_l|mobile_p: {property: value}}`, 17 властивостей з allowlist
  (`blockstyle.PROPERTIES`), кожна з власним регулярним виразом або переліком.
- Усе інше в `content` (slug, claims, media…) проходить без змін.

### Пріоритет стилів

1. Look сайту (розмітка, класи, базовий CSS шаблону) — 2. дизайн-токени сайту (`styled_look`) — 3. `custom_css`
сайту — 4. **локальний стиль блоку** (правила `.клас` наприкінці CSS сайту, за брейкпоінтами). Кольори блоку
можуть посилатися на токени (`var(--primary)`, `var(--accent)`…), тож зміна токена змінює й їх.

### Responsive

Desktop-first, як CSS сайтів: `base` → `tablet ≤991` → `mobile_l ≤767` → `mobile_p ≤479`. Властивість діє на своєму
брейкпоінті й вужчих, доки вужчий не задасть свою; зміна ширшого не чіпає власних значень вужчих
(`blockstyle.effective`, тести).

## 6. Фази

| Фаза | Зміст | Стан |
|---|---|---|
| 0 | розвідка, рушій, модель | зроблено |
| 1 | workspace, canvas, вибір, Navigator, Inspector (контент, відступи, розмір, типографіка, фон, межі, видимість), Add, порядок, видалення, дублювання, undo/redo, збереження, історія, відновлення | зроблено |
| 2 | брейкпоінти, наслідування, overrides | зроблено (див. звіт) |
| 3 | вкладеність (контейнери/секції з дітьми, колонки), дизайн-токени сайту в редакторі, серверний autosave — зроблено; повторно використовувані компоненти — далі | частково |
| 4 | AI Assistant у редакторі (операції над документом через AI Editor) | далі |
| 5–7 | медіа, SEO по сайту, пакетні зміни, hardening | далі |
