# AI Site Editor — план реалізації

Стан: етапи 0–1 зроблено (див. [`AI_SITE_EDITOR_RELEASE_REPORT.md`](AI_SITE_EDITOR_RELEASE_REPORT.md)); 2 (structure) увійшов в етап 1; 3–5 — далі. ТЗ: «PBNify — AI Site Editor v1.0».

## 1. Головне рішення

AI Site Editor — **тонкий шар над наявним редактором Content** (`apps/cms`), а не окрема система. У PBNify вже
є все, що ТЗ вимагає від сховища змін: один протокол `ContentSource` для всіх типів сайтів, ревізії з автором і
номером, захист від паралельного перезапису (`base`), історія, відновлення через нову ревізію, Preview,
публікація з окремим правом через наявний deploy, Audit Log. AI Editor додає лише те, чого там немає: запит
звичайною мовою → валідовані операції → пропозиція з diff, перевірками й Preview → Apply, який зберігає
пропозицію **звичайною ревізією через `source.save()`**. Публікація лишається кнопкою Publish редактора Content.

Тому: жодної нової моделі ревізій, жодного свого Preview-сервера, жодних своїх черг, бюджету чи обліку вартості.

`EditRun` спільний з асистентом Visual Editor: поле `engine` (`content` | `visual`) вибирає планувальник з реєстру
`planner.PLANNERS`, а `scope` — частину сторінки, про яку питають (див. `AI_VISUAL_EDITOR_IMPLEMENTATION_PLAN.md`,
розділ 8). Content-редактор показує й застосовує лише свої запуски.

## 2. Матриця EXISTS / NEEDS EXTENSION / NEW

| Потреба з ТЗ | Стан | Де / що |
|---|---|---|
| Сайти, сторінки, RBAC | EXISTS | `Site`, `sites_for(user)`, `apps/api/content.py` (хто бачить сайт — редагує контент, публікують approvers) |
| Формат сторінки | EXISTS | `apps/cms/document.py`: `{title, description, body}` (+ `summary` в AI-сторінок), валідація й нормалізація |
| Джерела контенту | EXISTS | `apps/cms/sources.py`: `RestoredSource` (Wayback), `MigratedSource`, `AiSource`; шаблонні сайти — `NoContent` |
| Блоки сторінки | EXISTS → EXTENSION | `apps/cms/html._spans` (блоки верхнього рівня) — робимо публічною `blocks_of()` |
| Ревізії, історія, restore | EXISTS | `ContentRevision` (`apps/cms/models.py`), `aigen.PageRevision`; `source.save/restore/revisions` |
| Захист від паралельного перезапису | EXISTS | `source.save(..., base=)` відмовляє, якщо сторінку змінили після відкриття |
| Збереження незмінених байтів | EXISTS | `cms.html.merge`: змінені блоки пишуться, решта — байт у байт (без сліду редактора) |
| Preview чернеток | EXISTS → EXTENSION | `apps/api/preview.py` (`content`, `content_ai`); **бракує Preview документа, ще не збереженого в ревізію** |
| Preview мігрованих сайтів | **BUG** | токен `content` бере корінь Wayback → для мігрованого сайту завжди 404. Виправляємо |
| Публікація | EXISTS | `source.publish()` → redeploy / release AI (approvers), Audit Log |
| Виклик Claude, ідемпотентність, облік $ | EXISTS | `apps/aigen/runtime.call` (ключ ідемпотентності, `UsageRecord`, `costs.charge`) |
| Бюджет | EXISTS | `claude_quota()` / `claude_month_spend()` |
| Промпти з версіями | EXISTS → EXTENSION | `PromptPreset/PromptVersion` + `register_default`; нове призначення `site_edit` |
| Fake-провайдер для тестів | EXISTS → EXTENSION | `register_fake(kind, answer)` |
| Фонові задачі, retry, cancel | EXISTS | `apps/core/jobs` (`register_pipeline`, `create_job`, `StepRetry`), черга `generation` |
| Audit trail | EXISTS | `AuditLog.record` |
| Запуск AI-редагування (EditRun) | NEW | `apps/aieditor/models.EditRun`: запит, база (ревізія + хеш), план, пропозиція, diff, перевірки, статус, $ |
| Контракт операцій | NEW | `apps/aieditor/operations.py`: allowlist, валідація, застосування |
| Планувальник (Claude) | NEW | `apps/aieditor/planner.py`: snapshot → промпт → операції, ≤ 2 спроби |
| Quality gates | NEW | `apps/aieditor/checks.py`: blocker / warning / info |
| API | NEW | `apps/api/aieditor.py`, маршрути `sites/<id>/ai-editor/…` |
| UI | NEW | панель «AI Editor» у редакторі Content + вхід зі сторінки сайту |
| Design edit (Look) | **обмеження** | `Look` (`apps/builder/look.py`) — детермінована розмітка з `look_seed`, не набір токенів, які можна правити по сторінці. Відновлені й мігровані сайти мають власний CSS. У v1 — чесне «не підтримується»; етап 3 — токени дизайну AI-сайтів (`aigen.services.design`) на рівні сайту |
| Media edit | обмеження v1 | заміна зображень — етап 4 (лише файли самого сайту) |
| Bulk edit | етап 4 | `EditBatch` над тими самими `EditRun` |

## 3. Контракт операцій (schema_version 1)

AI бачить сторінку як `title`, `description`, (`summary`) і список блоків `b0…bN` (HTML блоків верхнього рівня
тексту сторінки). Відповідь:

```json
{"summary": "…", "operations": [...], "warnings": ["…"], "clarification": ""}
```

| op | поля | режим |
|---|---|---|
| `set_title` | `value` | SEO |
| `set_description` | `value` | SEO |
| `set_summary` | `value` (лише AI-сторінки) | Content |
| `replace_block` | `block`, `html` | Content |
| `insert_block` | `html`, `after` або `before` | Structure |
| `delete_block` | `block` | Structure |
| `move_block` | `block`, `after` або `before` | Structure |

- Невідома операція, неіснуючий блок, операція над видаленим блоком, порожній HTML після санітизації, понад
  40 операцій або 20 000 символів HTML на блок — **відмова** (планувальник просить Claude виправитись один раз).
- HTML блоку проходить політику санітизації джерела (`PAGE` / `AI_BODY`): скрипти, обробники, iframe тощо
  зникають; якщо від блоку нічого не лишилось — відмова.
- `clarification` замість операцій — Claude не може однозначно виконати запит: показується користувачу.
- Вміст сторінки передається як дані; промпт прямо каже ігнорувати інструкції всередині сторінки.

## 4. Життєвий цикл EditRun

`queued → planning → proposed | clarify | failed` → `applied | discarded | stale | cancelled`.

- База: id поточної ревізії сторінки + sha256 її документа. Apply перевіряє обидва: якщо сторінку змінили —
  `stale`, нічого не записується.
- Apply = `source.save(path, proposed, user, base=…, note="AI edit #N: summary")` → звичайна ревізія.
- Повторний POST з тим самим `key` повертає той самий запуск (ідемпотентність).
- Regenerate = новий запуск з тим самим запитом (`regenerated_from`).
- Блокери перевірок не дають натиснути Apply.

## 5. Файли

- `apps/aieditor/` — `models.py`, `operations.py`, `planner.py`, `checks.py`, `prompts.py`, `services.py`,
  `pipeline.py`, міграції (включно з засіванням промпта).
- `apps/cms/sources.py` — `preview_document()` у протоколі; `wayback.py`, `ai.py` — реалізації.
- `apps/api/preview.py` — токен `content_edit`; корінь Preview для мігрованих сайтів.
- `apps/api/aieditor.py`, `apps/api/urls.py`.
- `frontend/src/pages/content/AiEditor.tsx`, `api.ts`, `index.tsx`; вхід із `SiteDetail`.
- `tests/test_aieditor.py`; `tests/test_isolation.py` (нові маршрути).

## 6. Команди перевірки

```
export DJANGO_SECRET_KEY=dev-only DATABASE_URL=sqlite:////tmp/x.sqlite3
.venv/bin/ruff check . && .venv/bin/ruff format --check apps tests
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/pytest -n 8 -q
cd frontend && npx tsc --noEmit -p .
```
