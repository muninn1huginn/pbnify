# Crawler Access — звіт функціонального приймального тестування

Дата: 2026-10-21/22. Робоча копія: `/home/developer/pbnify` (main + незакомічені правки, включно з новим контрактом overview від координатора: `pending_count` / `pending_sample` / `GET /api/crawler/sites/`).

**Вердикт: ФУНКЦІОНАЛЬНО ПЕРЕВІРЕНО (FUNCTIONALLY VERIFIED).**
Backend, API і реальний Caddy пройдено наскрізно на окремому стенді **на обох версіях, 2.11.7 (production-нода) і 2.8.4: по 267 PASS, 0 FAIL** (розділи 1–4, 9). verify.py: 18/18. Браузер (п. 8): **13/13 e2e**, двічі поспіль на тому самому стенді. Повний pytest: 385 passed з кожним Caddy. ruff, tsc і vite build чисті. Знайдено дефекти продукту D1–D3 і D5 (дрібний) та застарілий e2e-тест D4; усі виправлено й покрито регресійними тестами. Відкритих дефектів немає.

> Оновлення 2026-10-22 (друга сесія): дороблено все з розділу «Що ще треба» першої версії звіту: повторний прогін після D3 на обох Caddy, браузерна частина, повні pytest/ruff/tsc/build. По ходу виправлено застарілий e2e-тест (D4), прибрано `FutureWarning` у валідаторі regex (D5) і додано 3 нові e2e-тести.

## Тестове середовище

| Що | Значення |
|---|---|
| Стенд | `PBNIFY_DATA_DIR=$S/acceptance`, SQLite, Celery eager, fake-провайдери, `runserver 127.0.0.1:18766`, адмін `accept`. 4 сайти: acc0–acc2 на `node-fake-local-0001`, acc3 на `node-fake-local-0002`, усі `ingress=cloudflare_tunnel`. `PLATFORM_PUBLIC_IP=203.0.113.9`. |
| Caddy | `$S/caddy211/caddy` v2.11.7. Два екземпляри імпортують **ті самі файли** `local_nodes/*/caddy/*.caddy`, які записав деплоєр: «trusted» (`trusted_proxies static 127.0.0.1/32 ::1/128` + `client_ip_headers Cf-Connecting-Ip X-Forwarded-For`, як у `ansible/roles/site_node/templates/Caddyfile.j2`) і «untrusted» (без них). Після кожного apply виконувався `caddy reload`. |
| Клієнтські IP | 127.0.0.1 і ::1 напряму; будь-які інші адреси через `Cf-Connecting-Ip` / `X-Forwarded-For`. Запити лише від наших клієнтів до нашого локального Caddy. |
| Скрипти | `$S/acceptance-artifacts/` (`$S=/tmp/claude-1000/-home-developer-pbnify/86d709b2-62b8-4065-bca2-f12f127866a4/scratchpad`): `harness.py`, `reset_stand.sh`, `run_all.sh`, `s1_sources.py`, `s23_templates_actions.py`, `s456_ab_sim_proxy.py`, `s7_verify.py`, `s9_regression.py`, `migr_seed_old.py`, `migr_check_new.py`, `probe-re/probe_patterns.py` |
| Логи | `results.jsonl` (кожна перевірка: area/name/expected/actual/how), `run_all.log`, `s9.log`, `migr_check.log`, `migr_check_with_brace_rule.log`, `probe-re/result.txt` (до виправлення), `probe-re/result_after_fix.txt` |

Production не зачіпав: не було deploy, не чіпав compose-проєкт `pbnify`, не було SSH, БД production не змінював. Стенд іншого інженера (:18765) не чіпав. `.env` не завантажується (DATABASE_URL у стенді завжди явно вказує на SQLite).

## Результати за функціями

### 1. Network Sources — PASS (49/49)
`s1_sources.py`, API `/api/crawler/sources/…`.
- Додавання IPv4/IPv6/CIDR з нормалізацією (`10.20.0.5/24 → 10.20.0.0/24`, `2001:db8::1 → /128`, пробіли й `\n` по краях обрізаються): PASS.
- Відмова для `999.1.1.1`, `abc`, `/33`, `1.2.3`, `010.1.2.3`, `0.0.0.0`, `::`, multicast, `10.0.0.0/15`, `/0`, `2001:db8::/31`, `::/0`, двох адрес в одному полі, `` `whoami` ``, `{$HOME}`: PASS. Межі `/16` і `/32` приймаються.
- **`fe80::1%eth0` приймався (дефект D1)**, виправлено.
- Дублікати (`198.51.100.7`, `/32`, `10.20.0.9/24` усередині наявної /24) відхиляються. Групи та фільтр `?group=`, edit (name/cidr/enabled), edit на дублікат відхиляється, bulk вимикає/вмикає, delete: PASS.
- CSV: export → видалити все → import → export дає байт-у-байт той самий файл (з нотаткою, у якій кома, лапки й перенесення рядка). Повторний import дає `unchanged=N`. Один поганий рядок → 400, рядок 4 вказано, нічого не імпортовано. Дубль усередині файлу, dry_run, multipart з BOM, `enabled=no`, не-UTF-8 → 400: PASS.
- Кожна зміна є в Change Log (`source_created/updated/deleted`, `sources_bulk`, `sources_imported`): PASS.
- Самі по собі джерела нічого не змінюють: немає pending-сайтів, усі `.caddy` байт-у-байт ті самі, 81 реальний HTTP-запит до Caddy (3 UA × 3 IP на кожен сайт) дав той самий статус, тіло й CSP: PASS.

### 2. Response Templates — PASS (API/Caddy 46/46, браузер ✔)
`s23_templates_actions.py`.
- 6 вбудованих шаблонів (403/404/410/429/500/503), жоден не за замовчуванням, `default_templates={}`: PASS.
- Шаблон для кожного статусу з «важким» вмістом: плейсхолдери `{env.HOME} {http.request.uri} {args[0]} {args.0} {args[:]} {{x}} {}`, зворотні слеші (`\{ \} \\{ C:\path\ \`), рядки, схожі на маркер heredoc / `respond 200` / `<<EOF`, `import /etc/passwd`, `# comment`, кирилиця/емодзі/U+2028/U+2029/BOM, керівні символи `\x0b\x0c\x1b\x7f`, порожні рядки, тіло 50 КБ. **Усе це доходить до клієнта байт-у-байт** (порівняння SHA-256 тіла, по IPv4 і IPv6; gzip-відповідь після розпакування та сама): PASS.
- Версії: зміни HTML, CSS і заголовків створюють v2/v3/v4; той самий вміст нової версії не створює; v1 не змінюється; rollback до v1 створює v5 з вмістом v1 і приміткою "rollback to v1"; rollback до неіснуючої версії → 400: PASS.
- Статус шаблону змінити не можна (400). `is_default` через PATCH не записується. Default: один на статус, новий замінює старий. Default видалити не можна; шаблон, який використовує варіант, видалити не можна; невикористаний видаляється: PASS.
- Відмова: `{$`, NUL, >64 KiB, порожній HTML, зарезервовані заголовки (Set-Cookie, Location, Server, Retry-After, Content-Length, HSTS), ім'я заголовка з `\n`/пробілом/`{`, значення з `"`/`{}`/`\`/`\n`/backtick, 21 заголовок, значення 600 символів, той самий заголовок двічі: PASS (21 випадок).
- Ім'я шаблону з синтаксисом Caddy (`x}\n\trespond "pwn" 200\n{`) зберігається як дані й ніде в конфігу не з'являється: PASS.
- Preview повертає точне тіло і заголовки й нічого не зберігає; preview збереженої версії працює: PASS.
- Шаблон іншого статусу у варіанті: 400 через API (`s456`), також для Log Only і неіснуючого id: PASS.
- Браузер: CodeMirror, живий preview, ізоляція sandbox-iframe (script/onerror/`target=_top` не діють), версії, diff, rollback, default — `e2e/test_crawler_access.py::test_templates_editor_preview_versions_diff_rollback_default`, `::test_preview_runs_no_script_of_the_page`: PASS. Завантаження HTML/CSS саме файлом (file input) в e2e не покрито; вміст іде тим самим шляхом, що й введений у редактор.

### 3. HTTP-дії 403/404/410/429/500/503 — PASS (41/41)
Правила MJ12bot→403, DotBot→404, BLEXBot→410, DataForSeoBot→429 (Retry-After 120), serpstatbot→500, Barkrowler→503 (Retry-After 300).
- **Без шаблонів:** legacy-рендер (`respond @crawler_forbid 403`, без `handle`, heredoc і `?Content-Security-Policy`); голий статус, порожнє тіло, заголовки безпеки сайту, без `Server`; Retry-After лише для 429/503: PASS для всіх шести.
- **З шаблонами (по IPv4 і по IPv6):** статус; точна сторінка (HTML+CSS); `Content-Type: text/html; charset=utf-8`; CSP шаблону; `Cache-Control: no-store` або власний заголовок шаблону; власні заголовки; Retry-After для 429/503; HSTS / X-Frame-Options / XCTO / Referrer-Policy присутні; `Server` відсутній: PASS (12/12).
- Звичайні сторінки (`/`, `/nope` → 404, `/.env` → 404) для браузера і Googlebot зберігають строгу CSP сайту, а не CSP шаблону: PASS.
- Зміна шаблону робить сайти pending; до apply віддається стара сторінка, після apply нова. Template rollback + re-apply повертає v1. Endpoint `POST /api/sites/<id>/crawler_rollback/` повертає попередній snippet (сторінку v2) і позначає сайт pending; наступний apply повертає поточну: PASS.
- Apply, коли нічого не змінено, → 400 "Nothing to apply". Примусовий apply без змін дає ті самі байти і нуль pending: PASS.
- Якщо прибрати default для 410, повертається голий 410: PASS.

### 4. A/B — PASS (59/59 після виправлення D3)
`s456_ab_sim_proxy.py`.
- **Controlled** (джерела 127.0.0.1, ::1, 198.51.100.0/24, 2001:db8:10::/48 і вимкнене 192.0.2.0/24; варіанти A log / B 403 зі своїм шаблоном / C 503 з default-сторінкою):
  - Створення чернетки та її редагування (3 варіанти, сторінка варіанта); start → rollout succeeded; після нього нуль pending.
  - Запущений експеримент не можна редагувати чи видалити; джерело запущеного експерименту не можна видалити.
  - Розподіл A/B/C по трьох сайтах. acc3 поза експериментом не змінився.
  - AhrefsBot з 4 адрес усередині scope отримує варіант (B — точна сторінка, C — 503 з Retry-After 3600 і default-сторінкою). Ззовні (203.0.113.77, вимкнене 192.0.2.5, 2001:db8:99::1) отримує 200. Googlebot у scope → 200. Інші правила в scope працюють як зазвичай.
  - Stop: усі конфіги байт-у-байт як до старту; колишній scope отримує 200.
  - Applies містять "experiment started/stopped: E1". Change Log містить created/started/stopped; у started є environment, sources, assignments і сторінки варіантів. Зупинений експеримент повторно не запускається.
  - Редагування чернетки не потрапляло в Change Log (D3). Після виправлення на повторному прогоні є `crawler_experiment_updated`: PASS на 2.11.7 і 2.8.4.
- **Sandbox:** з джерелами — відмова; із сайтом на реальному (не fake) сервері — відмова з назвою сайту; на fake-серверах старт успішний, конфіги інших сайтів і другого сервера не змінилися, кожен клієнт (4 IP) отримує варіант 403/410: PASS.
- **All traffic:** експеримент, створений без `environment` (як до міграції), отримує `all_traffic`; з джерелами — відмова; кожен клієнт отримує варіант (200/429); симулятор збігається з Caddy: PASS.
- Редагування / start / stop для sandbox і all_traffic перевірено через API, форму й історію (Applies, Change Log) — у браузері (п. 8).

### 5. Симулятор `POST /api/crawler/simulate/` — PASS (26/26)
- **Критерій «відповідь реального Caddy = рішення симулятора» для кожного рядка (статус + тіло; для шаблону — тіло версії з `preview`).** 11 UA: Ahrefs, Semrush, MJ12, DotBot, браузер, Googlebot, порожній UA, «AhrefsBot Googlebot», конфлікт «MJ12bot DotBot», «Googlebot-News AhrefsBot», «petalbot ahrefsbot». Адреси: усі увімкнені джерела + outside (PLATFORM_PUBLIC_IP) + введені `198.51.100.0/24` (CIDR), `2001:db8:10::5`, `203.0.113.77`, `192.0.2.5` (вимкнене джерело), `::ffff:198.51.100.7`, `2001:db8:99::1`. Перевірено на кожному сайті A/B/C, на сайті поза експериментом, після вимкнення host-джерел і в all_traffic: розбіжностей 0.
- Окремо: стандартний набір адрес; вимкнене джерело не вважається scope; конфлікт правил → 403 (MJ12bot) має перевагу над 404; токен пошуковика звільняє навіть у scope.
- Некоректний ввід → 400 (13 випадків, жодного 500): поганий IP, `/8`, рядок замість списку, UA >1000 символів, 51 UA, нечислові source_ids, `site_id` null / відсутній / неіснуючий, `fe80::1%eth0`, `[null]`, некоректний JSON. Неіснуючий `source_id` мовчки ігнорується (200, лише рядок outside) — це поведінка, а не помилка; варто знати.

### 6. Повний цикл Caddy і довірений проксі — PASS (12 + перевірки з п. 3/4)
- validate → apply → HTTP → оновлення шаблону → re-apply → rollback шаблону і rollback конфігу сайту → повторна перевірка: див. п. 3, PASS.
- Повторний apply без змін: ті самі байти, pending немає: PASS.
- Невалідний конфіг відхиляється, попередній зберігається: перевірено реальним Caddy в існуючих тестах `tests/test_crawler_library.py::test_local_apply_validates_pages_with_caddy_and_rolls_back_a_bad_one` і `tests/test_crawlers.py::test_local_apply_refuses_a_config_caddy_rejects` (зелені з 2.11.7 і 2.8.4). На стенді знайдено реальний шлях до такого конфігу: дефект D2. До виправлення apply безпечно відмовляв і лишав попередній snippet, але блокував усі apply.
- **Визначення IP клієнта:**
  - trusted без заголовка (127.0.0.1 / ::1, джерела вимкнені) → 200;
  - `Cf-Connecting-Ip` IPv4 / IPv6, через ::1, `X-Forwarded-For` → варіант 403;
  - адреса поза scope і garbage-заголовок → 200;
  - **untrusted Caddy ігнорує `Cf-Connecting-Ip` / `X-Forwarded-For` (IPv4 і IPv6) → 200 (заголовок не довіряється, підробка неможлива)**: PASS (11 випадків).
- Вимкнення джерела під час експерименту робить сайти pending; після apply scope звужується: PASS.
- Обмеження: для серверів `direct` client_ip — це TCP-адреса клієнта. Це коректно, бо DNS не проксується через Cloudflare (`proxied=False` за замовчуванням). Якщо колись увімкнути orange-cloud без тунелю, scope бачитиме адреси edge Cloudflare.

### 7. verify.py — PASS (18/18, повторено в другій сесії)
`s7_verify.py` (у Django на БД стенду). `httpx.get` у verify перенаправлено на локальний Caddy (Host + `Cf-Connecting-Ip` = адреса платформи, як через тунель); уся логіка порівняння — продуктова.
- Правильний статус і правильний SHA-256 (саме обслужених байтів) для всіх 6 дій; для голого статусу `template_ok=None`: PASS.
- Невірна сторінка (статус правильний, SHA ні) → not ok, "without the page". Невірний статус (410 очікується, 404 віддається) → not ok: PASS.
- Connection refused, timeout (сокет мовчить, `HEALTHCHECK_TIMEOUT=2`), DNS-помилка → `ok=False` + error, **хибного PASS немає**: PASS.
- Платформа в scope отримує варіант (scoped). Платформа поза scope отримує звичайну відповідь. Віддати варіант адресі платформи поза scope = leak → виявлено: PASS.
- Реальний сервер (`_health`): невірна сторінка — це warning у журналі Applies, а не rollback: PASS.
- **Чи достатньо однієї проби з `PLATFORM_PUBLIC_IP`? Ні, і так задумано.** Проба доводить лише відповідь для однієї адреси (платформи) і одного UA на правило, з одного мережевого шляху. Якщо платформа поза scope, вона доводить відсутність витоку scope на цю адресу і правильність звичайної політики. Якщо платформа в scope, вона доводить сторінку/статус варіанта. Вона **не доводить**:
  - відповідь для інших адрес і scope (зокрема IPv6-джерел);
  - що `trusted_proxies` / `Cf-Connecting-Ip` на ноді налаштовані правильно для реальних клієнтів;
  - поведінку rate_limit-плагіна (його правила не пробуються);
  - відповіді для шляхів, відмінних від `/`;
  - стабільність у часі.
  
  Для fake-серверів проб немає взагалі (`local_health`), тому «Page shown» на стенді завжди «—».

  Порядок прогону важливий: `s7` очікує рівно 6 правил стенду після s1–s4. Якщо запустити його після `s9` (той додає 4 правила), падає одна перевірка `probes_for` («10 правил замість 6»). Це артефакт порядку, а не продукту; у правильному порядку 18/18.

### 8. UI у реальному браузері — PASS (13/13)
Headless Chromium (Playwright 1.48), стенд :18766, свіжий `frontend/dist` (`tsc -b --noEmit && npm run build`). Увесь набір `e2e/` двічі поспіль: 13 passed, 13 passed (тести ідемпотентні: імена з міткою часу, залишки зупиняються).

| Тест | Що перевіряє |
|---|---|
| `test_tabs_follow_the_url` | вкладки і `?tab=` |
| `test_network_sources_crud_and_csv` | CRUD джерел, групи, CSV export/import у UI |
| `test_templates_editor_preview_versions_diff_rollback_default` | CodeMirror, preview, версії, diff, rollback, default |
| `test_preview_runs_no_script_of_the_page` | sandbox-iframe не виконує скриптів сторінки |
| `test_api_errors_are_shown`, `test_failed_loads_show_an_error_with_retry` | помилки API, стан помилки з Retry |
| `test_controlled_experiment_from_the_form_and_the_simulator` | форма Controlled, **вибір сайтів пошуком через новий `SiteSelect`**, сторінка варіанта, Start → rollout, «Page shown», симулятор (**`SiteSelect` у симуляторі**), Applies, Stop |
| `test_sandbox_and_all_traffic_experiments_and_their_change_log[sandbox / all_traffic]` | **нові:** Environment = Sandbox / All traffic у формі, поле Test sources зникає, Start/Stop, у Change Log `experiment started` з `"environment"` і `experiment stopped` |
| `test_apply_bar_counts_pending_sites_and_applies` | **новий:** `pending_count` / `pending_sample` у ApplyBar («N sites not up to date»), Apply із UI → «Every deployed site (N) has the current policy» |
| `test_layout_holds_at_phone_width` | макет на 390 px |
| `e2e/test_sites.py` (2) | кнопка Files на Sites |

Спостереження (не дефект): симулятор раніше сам вибирав перший сайт. З `SiteSelect` сайт треба вибрати пошуком, до того `Simulate` неактивна. Для тисяч сайтів це логічно, тест тепер це фіксує.

### 9. Регресія — PASS (35/35 + міграція)
- **Міграція 0003 → 0005 на БД з даними:** старим кодом (`git archive 8b38409^`) створено 6 сайтів; правила forbid/throttle (2 значення Retry-After)/log/allow; overrides; запущений старий A/B; apply. Новим кодом виконано `migrate`. Результат:
  - правила, overrides, призначення не змінились;
  - експеримент `all_traffic`, running, варіанти без шаблонів;
  - 6 вбудованих шаблонів, жоден не default;
  - **render, access_hash і повний конфіг кожного сайту байт-у-байт ті самі, pending = []; snippets на диску не змінились** (`migr_check.log`): PASS.
  
  З правилом `Brace{1}Bot` рендер навмисно відрізняється (`\{` → `\x7b`): це виправлення бага поїдання бекслешу імпортом, а не регресія (`migr_check_with_brace_rule.log`).
- Немає автоматичної активації шаблонів (п. 2). Наявні правила 403/429 і далі відповідають 403/429.
- Широкі правила (`bot`, `(?i)bot`, `spider|crawl|bot`, `Mozilla/5.0 (compatible;`) відхиляються. Вузькі правила 403/404/410/500/503, які збігаються з пошуковиками поза семплами (`-News`, `petal`, `GoogleOther`, `qwantify`, `-Image`): **11 UA пошуковиків × 4 сайти × 3 IP → завжди 200**, у тому числі всередині controlled-scope. Не-пошуковий клієнт тим самим правилом блокується.
- Googlebot → кожна з 6 дій відхиляється всіма чотирма шляхами: правило, override сайту, bulk override, bulk rules. Експеримент із правилом пошуковика і 410 не стартує.
- Перенесення в Search Engines правила з override або дією 404/410/500/503/403/429 → 400; Log Only переноситься; назад з 410 — дозволено: PASS.

## Матриця покриття

| Функція | API | Backend | Caddy 2.11.7 | UI (браузер) | Результат |
|---|---|---|---|---|---|
| Network Sources CRUD/групи/bulk | ✔ | ✔ | — | ✔ | PASS |
| CSV import/export, атомарність | ✔ | ✔ | — | ✔ | PASS |
| Джерела не змінюють поведінку | ✔ | ✔ | ✔ 81 запит | — | PASS |
| Шаблони: версії/rollback/default/відмови | ✔ | ✔ | ✔ | ✔ | PASS |
| Спецсимволи байт-у-байт / injection | ✔ | ✔ | ✔ | — | PASS |
| Редактор, preview iframe, diff | — | — | — | ✔ | PASS (upload файлом не покрито e2e) |
| Дії 403…503 з/без шаблону, Retry-After, CSP | ✔ | ✔ | ✔ IPv4+IPv6 | — | PASS |
| A/B controlled | ✔ | ✔ | ✔ | ✔ | PASS |
| A/B sandbox | ✔ | ✔ | ✔ | ✔ | PASS |
| A/B all traffic / старі експерименти | ✔ | ✔ | ✔ | ✔ | PASS |
| Історія експерименту (Applies, Change Log) | ✔ | ✔ | — | ✔ | PASS (D3 виправлено, перевірено повторно) |
| Симулятор = Caddy | ✔ | ✔ | ✔ кожен рядок | ✔ | PASS |
| SiteSelect, ApplyBar `pending_count` | ✔ | ✔ | — | ✔ | PASS |
| Повний цикл, rollback сайту, re-apply | ✔ | ✔ | ✔ | — | PASS |
| Trusted proxy / підробка заголовка | — | — | ✔ trusted+untrusted | — | PASS |
| verify.py | — | ✔ | ✔ | ✔ «Page shown» | PASS |
| Пошуковики ніколи не блокуються | ✔ | ✔ | ✔ | — | PASS |
| Міграція 0003→0005, байт-ідентичність | — | ✔ | ✔ (validate) | — | PASS |
| Caddy 2.8.4 на стенді | ✔ | ✔ | ✔ 267/267 | — | PASS |

## Дефекти

| # | Опис | Severity | Виправлення | Регресійний тест | Статус |
|---|---|---|---|---|---|
| D1 | Джерело з IPv6-зоною (`fe80::1%eth0`) приймалося. Python (`contains`, симулятор) вважав `fe80::1` усередині, Caddy `client_ip` такого префікса ніколи не збігається, тож симулятор показував варіант, якого Caddy не віддає. | LOW | `apps/crawlers/sources.py:40-41` — `normalize` відхиляє `%` | `tests/test_crawler_acceptance.py::test_a_source_with_an_interface_zone_is_refused` | виправлено, зелений |
| D2 | Regex-правила, які приймав Python `re`, а RE2 у Caddy відкидає під час завантаження: повтор >1000 (включно з вкладеними добутками `(a{100}){100}`), `\Z`, `\N{…}`, `\u`, `\U`, прапорці `(?x)`/`(?a)`/`(?u)`, `(?#…)`. Будь-який apply будь-якого сайту з таким увімкненим правилом падав на `caddy validate` (rollout зупинявся на canary; конфіг лишався старим, але поліси не застосувались). Крім того: `[[:alpha:]]` Python читає інакше, ніж RE2 (розбіжність симулятор↔Caddy), а `{$HOME}` у regex Caddyfile-парсер підставляв зі змінної середовища (реальний regex у Caddy ставав `foo/home/developerbot`). | MEDIUM | `apps/crawlers/policy.py:41-74` (`NOT_RE2_SYNTAX`, `RE2_MAX_REPEAT`, `_repeat_too_large` — порт правила `repeatIsValid` з Go) і `:132-134` у `validate_pattern` | `tests/test_crawler_acceptance.py::test_regex_rules_caddy_cannot_load_are_refused` (14 шаблонів), `::test_regex_rules_re2_accepts_stay_allowed`, `::test_every_regex_the_validator_accepts_loads_in_caddy` (реальний Caddy) | виправлено, зелений з 2.11.7 і 2.8.4; повторна проба `probe-re/result_after_fix.txt`: усі прийняті патерни валідні в Caddy і без змін |
| D3 | Редагування чернетки експерименту (environment, sources, variants, сторінки) не записувалося в Change Log; записувались лише create/start/stop/delete. | LOW | `apps/api/crawlers.py:407-411` — `ExperimentViewSet.perform_update` пише `crawler_experiment_updated` (environment + змінені поля) | `tests/test_crawler_acceptance.py::test_editing_a_draft_experiment_is_in_the_change_log` | виправлено, зелений; на стенді PASS (2.11.7 і 2.8.4) |
| D4 | e2e `test_controlled_experiment_from_the_form_and_the_simulator` був прив'язаний до імен сайтів одного стенду (`stand0..2.test`) і до старого симулятора з вибраним за замовчуванням сайтом; після переходу на `SiteSelect` падав на будь-якому іншому стенді. Дефект тесту, не продукту. | LOW | `e2e/test_crawler_access.py`: сайти беруться з `GET /api/crawler/sites/` і вибираються пошуком; у симуляторі сайт вибирається явно; спільний `stop_leftovers` | сам тест | виправлено, зелений |
| D5 | Валідатор regex викликав `re.compile` до перевірки RE2-синтаксису, тож на `[[:alpha:]]` Python видавав `FutureWarning: Possible nested set` (у логах процесу при кожному такому вводі). | LOW | `apps/crawlers/policy.py` `validate_pattern`: `NOT_RE2_SYNTAX` перевіряється до компіляції, повідомлення те саме | повний pytest з `-W error::FutureWarning` | виправлено, зелений |

Критичних і HIGH-дефектів не знайдено.

## Змінені файли
- `apps/crawlers/sources.py` (D1, +2 рядки)
- `apps/crawlers/policy.py` (D2, +~37 рядків; правки інших розробників не чіпав)
- `apps/api/crawlers.py` (D3, +6 рядків)
- `apps/crawlers/policy.py` (D5: порядок перевірок у `validate_pattern`)
- `e2e/test_crawler_access.py` (D4; нові `test_sandbox_and_all_traffic_experiments_and_their_change_log` ×2, `test_apply_bar_counts_pending_sites_and_applies`)
- `tests/test_crawler_acceptance.py` (новий, 32 тести)
- `CRAWLER_ACCEPTANCE_REPORT.md` (цей звіт)
- Також перебудовано `frontend/dist` (`npx tsc -b --noEmit && npm run build`: без помилок, двічі — на початку першої й другої сесій)

## Прогони
Друга сесія (фінальні, на поточній робочій копії):

| Що | Команда | Результат |
|---|---|---|
| Приймальний прогін, Caddy 2.11.7 | `EXTRA_SECTIONS=s9_regression $S/acceptance-artifacts/run_all.sh` | **267 PASS, 0 FAIL** (`run_all.log`, `results_2117.jsonl`) |
| Приймальний прогін, Caddy 2.8.4 | `ACC_CADDY=$S/caddy/caddy EXTRA_SECTIONS=s9_regression …/run_all.sh` | **267 PASS, 0 FAIL** (`run_all_284.log`, `results_284.jsonl`) |
| verify.py | `run_all.sh` (s1–s4), потім `manage.py shell < s7_verify.py` | **18/18** (`s7_2117.log`) |
| e2e (Chromium) | `pytest e2e/` двічі поспіль | **13 passed**, **13 passed** |
| pytest, усі тести, Caddy 2.11.7 | `CADDY_BIN=$S/caddy211/caddy .venv/bin/python -m pytest -W error::FutureWarning` | **385 passed** |
| pytest, усі тести, Caddy 2.8.4 | `CADDY_BIN=$S/caddy/caddy …` | **385 passed** |
| Ruff | `.venv/bin/ruff check apps tests e2e` | All checks passed |
| TypeScript / Vite | `npx tsc -b --noEmit && npm run build` | 0 помилок, built |

pytest запускався з явними `PBNIFY_DATA_DIR`/`DATABASE_URL=sqlite:///…` у scratchpad, без `.env`.

## Що ще треба
Для функціонального прийняття нічого. Відкритих дефектів немає. Варто обговорити (не дефекти):
1. Симулятор мовчки ігнорує неіснуючі `source_ids`.
2. Для заблокованого бота запит до прихованого файлу (`/.env`) у режимі `handle` отримує сторінку шаблону, а в legacy-режимі 404 (`error` у Caddy йде раніше за `respond`, але пізніше за `handle`). Python-рішення шлях не враховує; verify пробує лише `/`.
3. Валідатор regex лишається наближенням RE2. Надійніше перевіряти патерн самим Caddy (`caddy validate`) при збереженні правила, якщо `CADDY_BIN` доступний.
4. e2e не покриває завантаження шаблону файлом (file input) і зміни через `?tab=` для Templates після reload; вміст перевірено через редактор і API.
5. Поза межами стенду (див. `RELEASE_AUDIT.md`): Prepare нод із новим `Caddyfile.j2` (`trusted_proxies`) і перевірка Cloudflare Tunnel наживо.

Стенд зупинено (runserver :18766 вбито, жодного запущеного мною Caddy не лишилось, стенд :18765 іншого інженера не чіпав). Дані стенду лежать у `$S/acceptance`.
