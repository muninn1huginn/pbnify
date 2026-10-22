# PBNify — Release Readiness Audit: Crawler Access, Network Sources, Response Templates, A/B, Caddy

Дата: 2026-10-22. Об'єкт: коміт `8b38409` (Crawler Access: network test sources, response templates, controlled
A/B tests) + `35d74b5`; виправлення аудиту — у робочій копії, **не закомічені** (див. §4).
Production deployment не виконувався (окремо, на прямий запит замовника, оновлено лише Caddy проксі консолі — §9).

Позначки серйозності: **CRITICAL** · **HIGH** · **MEDIUM** · **LOW**.

---

## 1. Перевірені компоненти

| Компонент | Як перевірено |
|---|---|
| Моделі, міграції `crawlers/0004`, `0005` | рев'ю `git diff 35d74b5..8b38409`; міграції на **копії production-бази** (pg_dump → Postgres 16): 0005 → 0003 → 0005, дані збережені (24 правила), `makemigrations --check` чистий |
| Політика й рендер Caddy (`apps/crawlers/policy.py`, `templates.py`, `apps/deploy/caddy.py`) | рев'ю; реальний Caddy **2.8.4 і 2.11.7** (2.11.7 — точна версія ноди `pbonica-node-1`, перевірено `caddy version` по SSH, checksum релізу збігся) |
| Застосування на ноді (`apps/deploy/deployers.py`) | рев'ю; реальний `sh` зі скриптом ноди; конкурентний запис |
| API (`apps/api/crawlers.py`, `crawler_library.py`) | рев'ю; права (`tests/test_isolation.py::test_every_route_has_a_rule`), негативні тіла запитів |
| Метрики / проби (`tasks.py`, `verify.py`, `metrics.py`) | рев'ю; паралельність проб |
| Фронтенд (`pages/CrawlerAccess.tsx`, `pages/crawler/*`) | `tsc`, `vite build`, **справжній браузер** (headless Chromium, Playwright) — `e2e/` |
| Інфраструктура | Docker Compose (`docker compose config`), Ansible `Caddyfile.j2` (валідація 2.8.4/2.11.7), proxy-headers, Cloudflare Tunnel, DNS-only для не-тунельних сайтів (`apps/pipeline/launch.py:186-191`) |
| Продуктивність | 3 000 / 10 000 / 20 000 сайтів на PostgreSQL 16 (§8) |

## 2. Результати тестів

| Набір | Команда | Результат |
|---|---|---|
| pytest (усі), Caddy 2.11.7 | `CADDY_BIN=…/caddy211/caddy .venv/bin/python -m pytest` | **385 passed** (§2.1) |
| pytest (усі), Caddy 2.8.4 | `CADDY_BIN=…/caddy/caddy .venv/bin/python -m pytest` | **385 passed** (§2.1) |
| pytest без Caddy | `.venv/bin/python -m pytest` | real-Caddy тести коректно `skip` (не PASS) |
| Ruff | `.venv/bin/ruff check apps tests e2e` | All checks passed |
| TypeScript | `cd frontend && npx tsc -b --noEmit` | 0 помилок |
| Vite production build | `npm run build` | ✓ built |
| Браузерні (Playwright, Chromium) | `PBNIFY_E2E_URL=… pytest e2e/` | **13 passed**, двічі поспіль на тому самому стенді (ідемпотентні; було 8 — додано Sandbox/All traffic + Change Log і ApplyBar, тест Controlled переведено на `SiteSelect`) |
| Приймальний прогін API + реальний Caddy | `run_all.sh` (див. `CRAWLER_ACCEPTANCE_REPORT.md`) | **267 PASS / 0 FAIL** на 2.11.7 і на 2.8.4; verify.py 18/18 |
| Міграції на копії prod | `migrate crawlers 0003` / `migrate` (Postgres 16) | OK, ~1 с кожен напрям |

### 2.1 Фінальний прогін
2026-10-22, поточна робоча копія (усі виправлення аудиту + приймального тестування), SQLite у scratchpad, без `.env`:

| Набір | Результат |
|---|---|
| `pytest -W error::FutureWarning`, Caddy 2.11.7 | 385 passed, 0 skipped |
| `pytest -W error::FutureWarning`, Caddy 2.8.4 | 385 passed, 0 skipped |
| `ruff check apps tests e2e` | All checks passed |
| `npx tsc -b --noEmit && npm run build` | 0 помилок, built |
| `pytest e2e/` (Chromium), двічі | 13 passed, 13 passed |
| Приймальний стенд, 2.11.7 / 2.8.4 | 267/267, 267/267; verify 18/18 |

Під час фінального прогону виправлено: e2e-тест експерименту був прив'язаний до імен сайтів одного стенду й до старого симулятора (після D4/`SiteSelect` падав); `validate_pattern` видавав `FutureWarning` на `[[:alpha:]]` (тепер RE2-перевірка йде до `re.compile`).

## 3. Знайдені дефекти

| # | Серйозність | Дефект | Доказ |
|---|---|---|---|
| D1 | **HIGH** | **Плейсхолдери Caddy виконувались у тілі шаблону.** Сніпети на нодах завжди підключаються `import`-ом, а `import` з'їдає один `\` перед `{`; екранування `\{` втрачалось, і Caddy підставляв `{env.*}` (змінні оточення процесу Caddy), `{http.request.*}` (відображення запиту, у т.ч. URI/заголовків → reflected-контент у HTML) | відтворення: `$S/imp.py` (single → `glow.test /home/developer`), на обох версіях; тест `test_any_page_content_reaches_the_client_byte_for_byte` падав (`/home/developer glow.test`) |
| D2 | **HIGH** (наявний з початку модуля) | **Літеральні `{}` у правилах означали в Caddy інше, ніж у Python**: contains-патерн `Bot{1}` → після `import` `Bot{1}` (квантифікатор) → Caddy блокує `Bot`. Обхід захисту «правило не зачіпає браузери»: `Safari{0}` = «Safar» → кожен браузер | `$S/imp2.py`: `escape('Bot{1}')` vs UA `Bot` → 418 (збіг) на 2.8.4 і 2.11.7 |
| D3 | **HIGH** (наявний, посилений) | **Гонка паралельних застосувань на одному сервері**: deploy-воркер виконує 4 задачі паралельно (`docker-compose.yml`, `-c 4`), скрипт ноди нічим не серіалізований → два apply/rollout/deploy перемішують `.prev`/`.had`, відкат може повернути чужий сніпет | рев'ю `deployers.write_script`; відсутність блокувань (`grep select_for_update|lock` — порожньо) |
| D4 | **HIGH** (продуктивність) | **`GET /api/crawler/` (відкриття Crawler Access) лінійно дорогий**: кожен сайт окремо будує й хешує політику | заміри до виправлення: 3 000 → 5,1 с; 10 000 → 16,8 с; 20 000 → **33,5 с**, RSS 1,1 ГБ (§8) |
| D5 | **MEDIUM** | Збір метрик: HTTPS-проби послідовно (сайти × проби × timeout); ручний «Collect now» обмежений 300 с → падіння на великих/повільних експериментах; плюс N+1 (`effective_policy` на кожен сайт) | рев'ю `tasks.collect_experiment` |
| D6 | **MEDIUM** | CSV-імпорт з рядком, довшим за заголовок → **500** (`AttributeError: 'list' object has no attribute 'strip'`) | `$S/test_probe_audit.py` |
| D7 | **MEDIUM** | Перевірка overrides при переносі правила в Search Engines дивилась лише на 403/429 — override 410/404/500/503 дозволяв «пошуковик, що блокується» | `apps/api/crawlers.py` (було `[Action.FORBID, Action.THROTTLE]`) |
| D8 | **LOW** | 500 замість 400: preview (`status`/`version`/`template` невалідні, а також status=200 приймався), sources bulk (`ids` не список), simulate (`site_id` не число; рядок `user_agents` ітерувався посимвольно) | `$S/test_probe_audit.py` |
| D9 | **LOW** | CSV-імпорт читав файл будь-якого розміру в пам'ять до перевірки | рев'ю `import_csv` |
| D10 | **LOW** | Sandbox мовчки ігнорував вибрані Test sources (UI їх показував) | рев'ю `policies_for` (скоуп лише для `controlled`) |
| D11 | **LOW** | `make_default` під конкуренцією → IntegrityError (500) з обмеження «один default на статус» | рев'ю `templates.make_default` |
| D12 | **LOW** | Нові вкладки при помилці запиту показували нескінченний спінер (немає error state) | рев'ю `if (!data) return <Loading/>` |
| D13 | **LOW** | Порядок старту: воркери й beat не чекали `migrate` (його виконував `web`) — вікно, коли задача бачить стару схему | `docker-compose.yml` (було `command: sh -c "python manage.py migrate … && gunicorn …"`) |

## 4. Виправлені дефекти

| # | Виправлення | Регресійний тест |
|---|---|---|
| D1 | `apps/crawlers/templates.py:124-127` — кожна дужка `\\{` (розраховано на `import`); docstring модуля пояснює інваріант | `tests/test_crawler_library.py::test_any_page_content_reaches_the_client_byte_for_byte` (9 класів вмісту: плейсхолдери `{args[0]}` `{env.HOME}` `{http.request.host}`, керівні символи, Unicode-роздільники, `\`, рядки як маркер heredoc, 60 KiB рядок, …) — реальний Caddy через `import` |
| D2 | `apps/crawlers/policy.py:51-80` — `LITERAL_BRACES` (`\x7b`/`\x7d`), `brace_safe()` для regex-правил; той самий вираз у Python і в Caddy; відмова для `\\{` (`policy.py:94-96`) | `test_braces_in_rules_mean_in_caddy_what_they_mean_in_python` (включно з `Safari{0}` проти браузерів у реальному Caddy) |
| D3 | `apps/deploy/deployers.py:30-40` — `flock -w 300` на `/etc/caddy/sites/.pbnify.lock` у `write_script`/`restore_script` (exit 6 при таймауті); `LocalDeployer._lock` (fcntl). `flock` є на ноді (util-linux 2.38.1, перевірено) | `tests/test_crawlers.py::test_node_writes_wait_for_each_other`, `::test_local_writes_wait_for_each_other` |
| D4 | (а) `apps/crawlers/policy.py` `policies_for` — сайти з однаковими налаштуваннями ділять один об'єкт політики, queryset іде підзапитом (`sites.values("pk")`), без величезних `IN`-списків; (б) `apps/crawlers/services.py` `pending_site_ids()` — без ORM-об'єктів сайтів, хеш на кожну унікальну політику один раз; (в) `GET /api/crawler/` більше не віддає списки всіх сайтів: `deployed_count`, `pending_count`, `pending_sample` (20); (г) новий `GET /api/crawler/sites/?q=&ids=&pending=&limit=` (серверний пошук, ≤ 50); (ґ) фронтенд `pages/crawler/SiteSelect.tsx` — вибір сайтів в експерименті й симуляторі з серверним пошуком, ApplyBar на лічильниках | `test_sites_with_the_same_settings_share_one_policy_hashed_once`, `test_the_overview_never_carries_every_site_and_sites_are_searched_on_the_server`, `test_isolation.py` (новий маршрут), e2e New Experiment (вибір сайтів пошуком); заміри «після», §8 |
| D5 | `apps/crawlers/tasks.py:59-97` — політики одним `policies_for`, проби в `ThreadPoolExecutor(8)` | `test_answer_probes_of_a_collection_run_in_parallel` (8 сайтів × 0,4 с < 1,6 с) |
| D6 | `apps/crawlers/sources.py:94-96` — рядок з зайвими значеннями → помилка рядка | `test_bad_request_bodies_are_400_not_500` |
| D7 | `apps/api/crawlers.py:75` — `action__in=BLOCKING` | `test_a_rule_cannot_become_a_search_engine_while_a_site_answers_it_with_any_status` |
| D8 | `apps/api/crawler_library.py:29-62` — серіалізатори вхідних даних `BulkInput`, `RollbackInput`, `PreviewInput` (status лише з `ResponseTemplate.Status`), `SimulateInput` (ліміти довжин) | `test_bad_request_bodies_are_400_not_500` (13 випадків) |
| D9 | `MAX_IMPORT_BYTES = 1 MiB`, перевірка до читання | `test_an_oversized_import_is_refused_before_it_is_read` |
| D10 | `services.check_experiment` — Sandbox з джерелами відхиляється; UI показує/надсилає джерела лише для Controlled | `test_a_sandbox_refuses_test_sources_it_would_ignore` |
| D11 | `templates.make_default` — `select_for_update` рядків статусу | `test_make_default_takes_the_status_rows_lock` |
| D12 | `frontend/src/pages/crawler/shared.tsx` — `QueryState` (помилка + Retry) у вкладках Sources, Templates, Versions, сторінці | `e2e/test_crawler_access.py::test_failed_loads_show_an_error_with_retry` |
| D13 | `docker-compose.yml` — одноразовий сервіс `migrate`; усі сервіси образу застосунку `depends_on: migrate: service_completed_successfully`; `web` лише gunicorn | `docker compose config`; **живий ізольований запуск** (`docker compose -p pbnifyaudit up -d --build migrate web worker-deploy beat`, окрема підмережа, без proxy): `migrate` Exited (0) → потім Started web / worker-deploy / beat; web відповідає; проєкт прибрано `down -v` |

## 5. Невирішені проблеми

| # | Серйозність | Проблема | Рекомендація |
|---|---|---|---|
| U1 | MEDIUM | **Нода `pbonica-node-1` ще без нового `Caddyfile.j2`** (`grep -c trusted_proxies` = 0). До Prepare контрольований експеримент на тунельних сайтах нікого не зачепить (безпечна відмова), а `client_ip` у логах = 127.0.0.1 | Prepare на кожній ноді після релізу |
| U2 | MEDIUM | Apply масштабується лінійно: 20 000 сайтів ≈ 200 с (валідація Caddy на кожен сервер; 10 серверів паралельно). Прийнятно для rollout-хвиль, але Apply «всього одразу» довгий | `CRAWLER_ROLLOUT_PARALLEL` під кількість ядер; інкрементальні applies |
| U3 | LOW | Admin може задати в шаблоні власний `Content-Security-Policy` (дозволено за дизайном) і цим дозволити скрипти на сторінці помилки | лишити як можливість адміна; задокументовано в UI |
| U4 | LOW | CSV-експорт префіксує `'` до значень, що починаються з `= + - @` (захист від формул) — при повторному імпорті такі `name/notes` отримають апостроф. `cidr` не зачеплено | прийнятно |
| U5 | LOW | `verify.check` перевіряє рішення лише з однієї адреси (`PLATFORM_PUBLIC_IP`): з неї видно або сторінку експерименту (якщо адреса в джерелах), або що скоуп не «протікає» назовні, але не обидва водночас і не інші мережеві умови | додати адресу платформи як окреме тестове джерело для тих експериментів, де треба перевіряти сторінку; повне покриття — приймальне тестування (окремий звіт `CRAWLER_ACCEPTANCE_REPORT.md`) |
| U6 | LOW | Рендер сніпетів (`_prepare`) робить ~4 запити на сервер (не на сайт): 20 000 сайтів / 400 серверів → 1 720 запитів, 21,5 с; запис стану після apply — ~2 запити на сайт (42 120 на 20 000) | об'єднати `policies_for` для хвилі; `bulk_update` стану |
| U7 | MEDIUM | Платформа загалом на 20 000 доменів не перевірялась (моніторинг, Wayback, генерація, бекапи), і хост консолі 5 ГБ RAM | окремий навантажувальний тест; ≥ 16 ГБ RAM |

## 6. Неперевірені сценарії

- Реальна нода з SSH-деплоєром під навантаженням (застосування на prod не виконувалось за правилами аудиту); перевірено скрипт ноди реальним `sh` і локальний деплоєр із реальним Caddy.
- Cloudflare Tunnel наживо з `trusted_proxies` (нода ще не перепідготовлена — U1); логіку перевірено на реальному Caddy з тим самим global-блоком.
- Поведінка при недоступній VPS перевірена на рівні коду й тестів (виняток SSH → результат з помилкою, нічого не записано; проба → `error`, `ok=False`), без реального обриву мережі до ноди.
- Повна функціональна приймальна перевірка виконана: `CRAWLER_ACCEPTANCE_REPORT.md`, вердикт FUNCTIONALLY VERIFIED. Не покрито e2e лише завантаження шаблону файлом (file input).

## 7. Security findings

| Перевірка | Результат | Доказ |
|---|---|---|
| Авторизація нових API | усі `IsAdmin + SecondFactorDone`; оператор → 403 | `test_operators_cannot_reach_the_library`; `test_isolation.py::test_every_route_has_a_rule` (кожен маршрут має правило) |
| CSRF | DRF SessionAuthentication; фронтенд надсилає `X-CSRFToken` (`api.ts`, `postForm`) | рев'ю |
| XSS у UI | `dangerouslySetInnerHTML` відсутній; тексти через React | `grep -rn dangerouslySetInnerHTML frontend/src` — порожньо |
| Sandbox preview | `<iframe sandbox="">` + `srcDoc`: без скриптів, opaque origin, без навігації top | `e2e::test_preview_runs_no_script_of_the_page` (script/onerror/`target=_top` не діють) |
| Ін'єкція в Caddy-конфіг | тіло — heredoc з маркером на хеші, маркер подовжується, якщо зустрічається в тілі; `{$` відхилено; дужки екрановано (D1); імена заголовків `^[A-Za-z0-9][A-Za-z0-9-]{0,63}$`, значення без `"` `` ` `` `{}` `\` і керівних символів; CIDR нормалізується `ipaddress`; патерни правил — наявна валідація + D2 | `test_body_composition_and_what_is_refused`, `test_any_page_content…`, `test_braces_in_rules…` |
| Небезпечні заголовки | заборонені: hop-by-hop, `Set-Cookie`, `Server`, `Location`, `Content-Encoding`, `Retry-After`, усі заголовки безпеки сайту | `templates.RESERVED_HEADERS`; тест вище |
| CSP | звичайні сторінки — строгий CSP сайту (на сайтах із шаблонами як `?CSP`, значення те саме); шаблон — `default-src 'none'; style-src 'unsafe-inline'; img-src data:; …` | `test_caddy_serves_the_pages_and_the_scope_exactly_as_the_policy_decides` (перевіряє обидва) |
| Path traversal | нові endpoint'и не працюють з файлами; домени в шляхах валідуються `validate_domain_name` (наявне) | рев'ю |
| Довіра proxy headers | `trusted_proxies static 127.0.0.1/32 ::1/128` — лише локальний cloudflared; не-тунельні сайти DNS-only (`proxied=False`), клієнт приходить напряму, заголовкам не довіряють | `Caddyfile.j2`; `apps/pipeline/launch.py:186-191` |
| Скоуп не блокує сторонніх | поза джерелами — звичайна політика; порожній скоуп = нікого | `test_a_controlled_experiment_answers_only_its_sources`, real-Caddy `[False]`-варіант |
| Захист пошуковиків | усі дії-відповіді (D7) | `test_new_answering_actions…`, `test_a_rule_cannot_become_a_search_engine…` |

## 8. Performance measurements

Середовище: PostgreSQL 16 (одноразовий контейнер), Caddy 2.11.7, fake-сервери (50 сайтів на сервер), увімкнені
правила (403, 429, 410), override на кожному 7-му сайті, default-шаблон 403, контрольований експеримент на 10%
сайтів із шаблоном 410. Скрипт: `$S/perf.py`, `$S/perf_run.sh` (`$S` = scratchpad сесії). Пам'ять — пік
`tracemalloc` на операцію та `ru_maxrss` процесу. Запити — `connection.execute_wrapper` (кожен запит).

### До виправлення D4

| Метрика | 3 000 | 10 000 | 20 000 |
|---|---|---|---|
| `policies_for` (усі сайти) | 1,35 с · 8 запитів · 24 МБ | 4,69 с · 8 · 78 МБ | 9,65 с · 8 · 156 МБ |
| `pending_sites` | 2,43 с · 9 запитів | 8,59 с · 9 | 17,13 с · 9 |
| Генерація всіх сніпетів | 3,5 с (258 запитів = на сервер) | 11,7 с (860) | 23,4 с (1 720) |
| Розмір сніпета (сер./макс.) | 4 987 / 9 110 Б | 4 992 / 9 136 Б | 4 996 / 9 137 Б |
| **Apply усіх з `caddy validate`** | **30,8 с**, 3 000/3 000 ok, validated | **101,0 с**, 10 000/10 000 | **200,9 с**, 20 000/20 000 |
| Pending після apply | 0 | 0 | 0 |
| Повторний apply без змін (200 сайтів) | 1,3 с | 1,4 с | 1,5 с |
| **`GET /api/crawler/`** | **5,1 с** | **16,8 с** | **33,5 с** |
| `POST /api/crawler/simulate/` (1 сайт) | 0,034 с · 8 запитів | 0,032 с | 0,036 с |
| `GET /api/crawler/templates/` | 0,030 с · 1 запит | 0,029 с | 0,030 с |
| Пік RSS процесу | 282 МБ | 636 МБ | 1 108 МБ |
| Індекс overrides (`EXPLAIN ANALYZE`, 500 сайтів) | Index Scan, 0,26 мс | 0,24 мс | 0,26 мс |

N+1: кількість запитів `policies_for`/`pending_sites` фіксована (8/9) незалежно від N — **немає N+1**.
(У прогоні «до» лічильник 10k/20k для операцій після apply показував 0: журнал Django обмежений 9 000 запитів —
у прогоні «після» замінено на `execute_wrapper`.)

### Після виправлення D4 (фінальний код)

| Метрика | 3 000 | 10 000 | 20 000 |
|---|---|---|---|
| **`GET /api/crawler/`** | **0,23 с** · 17 запитів (було 5,1 с) | **0,36 с** · 17 (було 16,8 с) | **0,56 с** · 17 (було 33,5 с) |
| `pending_site_ids` (усі сайти) | 0,052 с · 9 запитів · 1 МБ | 0,128 с · 9 · 2,4 МБ | 0,52 с · 9 · 4,5 МБ |
| `GET /api/crawler/sites/?q=` (пошук) | 0,008 с · 2 запити | 0,012 с · 2 | 0,017 с · 2 |
| `GET /api/crawler/sites/?pending=1` | 0,071 с · 9 | 0,207 с · 9 | 0,385 с · 9 |
| **Apply усіх з `caddy validate`** | **29,6 с**, 3 000/3 000 ok | **96,9 с**, 10 000/10 000 | **190,7 с**, 20 000/20 000 |
| Запити БД під час apply | 6 318 (~2 на сайт: стан застосування) | 21 060 | 42 120 |
| Пік пам'яті apply (tracemalloc) | 87 МБ | 214 МБ | 372 МБ |
| Pending після apply | 0 | 0 | 0 |
| Повторний apply без змін (200 сайтів) | 1,4 с | 1,4 с | 1,4 с |
| Генерація всіх сніпетів | 3,2 с | 10,7 с | 21,5 с |
| Simulate (1 сайт) / список шаблонів | 0,026 / 0,027 с | 0,028 / 0,028 с | 0,029 / 0,028 с |
| Пік RSS процесу (весь сценарій) | 219 МБ (було 282) | 426 МБ (було 636) | 683 МБ (було 1 108) |

Висновок по масштабу: інтерфейс і API Crawler Access на 20 000 сайтів відповідають за < 0,6 с, кількість
запитів не залежить від кількості сайтів. Apply лінійний (~9,5 мс/сайт на fake-серверах із реальним
`caddy validate`); на реальних нодах додадуться SSH і HTTPS-перевірки кожного сайту — не вимірювалось.
Хост консолі має 8 CPU і 5 ГБ RAM (3,5 ГБ зайнято) — для 20 000 доменів рекомендовано ≥ 16 ГБ.

Паралельні Celery jobs: apply виконує сервери паралельно (`CRAWLER_ROLLOUT_PARALLEL=10`) і серіалізує записи на
одну ноду (D3). Проби збору — 8 паралельно (D5).

## 9. Deployment risks

| Ризик | Серйозність | Стан |
|---|---|---|
| Ноди без нового `Caddyfile.j2` (U1) | MEDIUM | потрібен Prepare; до того — безпечна відмова |
| Версія Caddy | — | нода 2.11.7 = latest (`apt-cache policy caddy`: Installed = Candidate = 2.11.7). Проксі консолі оновлено з 2.8.4 до **2.11.7** на прямий запит (`docker compose up -d --no-deps proxy`; `caddy validate` конфігу консолі на 2.11.7 — Valid; HTTPS 200; той самий том `caddy_data` → той самий внутрішній CA). Зміна `docker-compose.yml` у робочій копії |
| Міграції | LOW | перевірено на копії prod вперед/назад; новий сервіс `migrate` (D13) змінює порядок старту — **ще не застосовано на prod** |
| Мінімальна версія Caddy на нових нодах | LOW | heredoc і `client_ip` потребують ≥ 2.7; роль ставить з upstream `stable` (2.11.x). Без версії ≥ 2.7 apply не пройде `caddy validate` і відкотиться (безпечно) |
| Timeout / retry / rollback / логування | — | SSH 600 с на команду, lock 300 с (exit 6), validate → restore + reload; health → restore; результати в `Rollout.results`, `SiteAccessState.last_result`, AuditLog (Change log) |
| Поетапне оновлення | — | canary-сервер, хвилі `batch_size`, зупинка на першій помилці (наявне, тести `test_rollout_goes_server_by_server…`) |
| Gunicorn timeout 330 с vs `GET /api/crawler/` | — | після D4: 0,56 с на 20 000 сайтів (§8) |
| Зміна контракту `GET /api/crawler/` (D4) | LOW | єдиний споживач — фронтенд того ж релізу; фронтенд і бекенд мають деплоїтись разом (так і робить `deploy.sh`) |

## 10. Фінальний висновок

**Готово до релізу з умовами.** CRITICAL-дефектів не знайдено. Усі HIGH (D1–D4), MEDIUM (D5–D7) і LOW (D8–D13) виправлено, на кожен є регресійний тест. Фінальний прогін (§2.1) зелений на обох версіях Caddy, у браузері й на приймальному стенді.

Перед і під час релізу:
1. **Закомітити** робочу копію (виправлення аудиту, приймального тестування, `e2e/`, `SiteSelect.tsx`, `docker-compose.yml`). Зараз нічого з цього не закомічено.
2. Деплоїти фронтенд і бекенд разом (зміна контракту `GET /api/crawler/`, D4).
3. Перший старт на prod пройде через новий сервіс `migrate` (D13): переконатись, що він `Exited (0)`, до того як піднімуться `web`/воркери.
4. **Prepare на кожній ноді** (U1), щоб отримати `trusted_proxies` / `Cf-Connecting-Ip`. До цього контрольовані експерименти на тунельних сайтах безпечно нікого не зачіпають, тож запускати їх на prod варто лише після Prepare.

Після релізу (не блокують): U2/U6 (швидкість Apply на десятках тисяч сайтів), U7 (навантажувальний тест платформи загалом і RAM консолі), обговорення з приймального звіту (симулятор ігнорує неіснуючі `source_ids`; `/.env` для заблокованого бота в режимі шаблонів; валідація regex самим Caddy).
