# Redirect Manager v1.0: стан виконання ТЗ

Стан на 2026-10-24 (оновлено після перевірки збірки й тестів). **Нічого не закомічено й не задеплоєно** (так вимагає ТЗ, п. 15). Усі зміни лежать у робочому
дереві.

## Зроблено

| Пункт ТЗ | Стан | Де |
|---|---|---|
| 15. Дослідження `apps/deploy`, сніпетів, пайплайну | ✅ | Сніпет сайту — `caddy_site_config`; запис через `write_web` (`.prev`, `caddy validate`, reload, повернення при відмові) |
| 10. Моделі | ✅ | `apps/redirects/models.py`: `RedirectRule` (+ `live`: копія з останнього деплою, `remove_on_deploy`, `source_query`), `RedirectImportBatch`, `RedirectRevision`, `RedirectCheck`, `RedirectSettings`; міграція `0001_redirects` |
| 2. Правило (Exact/Prefix, 301/302/307/308, Query Policy) | ✅ | `services.save_rule`; Regex не підтримується (як у ТЗ) |
| 4. Validation Engine (усі 10 пунктів) | ✅ | Чисті функції `urls.py` (схеми, `javascript:`, хости, службові шляхи) і `graph.py` (дублікати, цикли з 2 і більше правил, ланцюжки, конфлікти Exact/Prefix, prefix-петлі, query policy, сторінка, яку ховає редирект, редирект на 404) |
| 5. Chain Optimizer | ✅ | `graph._chain`: пропонує A→C, B→C лише для постійних (301/308) однакових exact-правил; застосовується тільки кнопкою |
| 6. Caddy Integration | ✅ | `render.py`: один `route`, детермінований порядок (exact з query → exact → prefix від найдовшого), prefix через екранований `path_regexp`, `{?query}`. Підключено як компонент `caddy_site_config(redirects=...)`; другої системи деплою нема. Перевірено на справжньому Caddy 2.11.7 |
| 7. Deploy Lifecycle (Draft→…→Active/Failed/Disabled) | ✅ | Job `redirects_deploy` (`pipeline.py`): wait → write (`configure_site_web`, валідація) → verify (живі HTTP-перевірки, при збої відкат через `rollback_site`) → finish (live-копії, ревізія). Деплой релізу пише лише живі копії, тож правки не потрапляють на сайт без деплою |
| Rollback | ✅ | `services.rollback(revision)`: правила повертаються як були в ревізії, далі звичайний деплой |
| 8. Live Redirect Tester | ✅ | `tester.py`: GET без cookies, тайм-аут, ліміт тіла 64 KB, ліміт переходів, виявлення циклу, SSRF (лише домен сайту; зовнішні адреси — тільки за налаштуванням і після перевірки, що IP публічні). Результат зберігається в `RedirectCheck` |
| 3. CSV Import | ✅ | `importer.py`: preview обов'язковий, дублікати, конфлікти, Skip/Update, перевірка разом з наявними правилами (цикли), часткове застосування, звіт CSV (через `csv_response`, із захистом від формул) |
| 9. Automatic Redirect Creation | ⚠️ частково | `auto.py`: **AI Generator** — реліз, що переміщує сторінку, при виході наживо пропонує чернетки (хук в `aigen.services.release.on_activated`, захищений від помилок). **Wayback** — кнопка «запропонувати» для старих адрес з query (`/page.php?id=3` → `/page__q….php/`). **CMS rename, Link Placement rename, Publishing slug change** — у коді немає таких подій, тож підключати нічого; є загальна функція `auto.suggest(site, old, new, origin=…)` |
| 11. API | ✅ | `apps/api/redirects.py`, маршрути в `apps/api/urls.py`; доступ через `sites_for(user)`, Settings — лише адміни. Додатково: `bulk`, `export`, `shorten`, `suggest`, `import/<id>/apply`, `import/<id>/report` |
| 12. Notifications | ✅ | `redirects.deploy_failed` (+ `redirects.deployed`), `redirects.loop`, `redirects.verify_failed`, `redirects.batch_completed` |
| 13. Тести | ✅ | `tests/test_redirects.py`, 36 тестів. Охоплено: URL/юнікод/кодування/слеш/query, цикли, ланцюжки, колізії, рендер, справжній Caddy (`CADDY_BIN`), деплой, відмова `caddy validate` з відновленням, збій перевірки з відкатом, rollback, очікування конкурентних задач сайту, CSV, тестер і SSRF, Wayback, API та ізоляція. Ізоляція також у `tests/test_isolation.py`. Повний набір проєкту: 736 passed, 0 skipped (з `CADDY_BIN`). E2e: `e2e/test_redirects.py` (чернетка → Validate → Deploy → Active → ревізія → видалення під час деплою; CSV preview із циклом і `javascript:`, цикл через форму, Issues, відмова деплою); увесь `e2e/` — 23 passed на свіжому стенді |
| 1. Інтерфейс | ✅ | `frontend/src/pages/redirects/{index,shared}.tsx`: розділ Redirects (Rules, Import, Issues, History, Settings), групові дії, Test, вкладка Redirects на сторінці сайту, пункт меню. `npm run build` зелений |

## Змінені чужі модулі (мінімально)

- `apps/deploy/caddy.py`, `deployers.py`, `services.py`: новий параметр `redirects` у сніпеті; `site_web_config` бере живі редиректи.
- `apps/aigen/services/release.py`: один виклик `ai_release_live` при виході релізу наживо.
- `.forgejo/workflows/ci.yml`: у job `python` ставиться Caddy 2.11.7 (SHA256 закріплено, звірено з офіційним checksums) і задається `CADDY_BIN`, тож тести з Caddy більше не пропускаються в CI.
- `apps/notifications/catalog.py`, `config/settings.py` (`INSTALLED_APPS`), `apps/api/urls.py`, `tests/test_isolation.py`, `frontend/src/App.tsx`, `frontend/src/pages/SiteDetail.tsx`.

## Виправлено під час перевірки

- Source `javascript:alert(1)` (або `data:…`, `mailto:…`) без `/` на початку приймався як шлях `/javascript:alert(1)`. Тепер відхиляється (`urls.parse_source`); шлях на кшталт `/a:b/` і далі дозволений. Знайдено e2e-тестом імпорту CSV.

## Що лишилось

1. Обмеження v1: source лише на домені сайту (без «підтверджених старих доменів», бо в PBNify немає такого реєстру); редирект із `www.` не потрібен, бо `www.` і так веде на основний домен.
2. Після дозволу — коміт і деплой.
