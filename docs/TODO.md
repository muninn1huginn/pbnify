# Що треба зробити

Стан на 2026-10-28. Усе, що вже зроблено, — у `main` і на https://10.0.60.11; що й як працює — у [`../README.md`](../README.md).
Тут лише відкрите, від найважливішого. Кожен пункт написано так, щоб за нього можна було взятися без попередньої історії.

## 0. CI/CD: деплоїти образ, який пройшов перевірки

Зараз CI збирає образ, сканує (Trivy), підписує (cosign) і пушить у реєстр, а сервер **збирає свій** (`deploy.sh` →
`docker compose build`): перевірено одне, працює інше. Зробити:
1. переконатися, що в Forgejo задано `REGISTRY_TOKEN` (+ `COSIGN_PRIVATE_KEY`), інакше джоба `image` лише попереджає;
2. `docker-compose.yml`: `x-app` → `image: ${PBNIFY_IMAGE:-pbnify-app}` поруч із `build: .` (один образ для всіх
   сервісів замість образу на сервіс);
3. `deploy/ci/server-deploy.sh <sha>`: якщо в `.env` є `PBNIFY_IMAGE_REPO`, то `docker pull $repo:$sha`,
   `cosign verify --key deploy/cosign.pub` (провал перевірки — зупинка, без збірки), `PBNIFY_IMAGE=$repo:$sha`,
   `deploy.sh` без `build`; немає змінної — збірка, як зараз;
4. деплой тоді триває секунди (без збірки на сервері), а відкат — `docker pull` попереднього `<sha>`.

## S. Масштаб 20 000 сайтів: що лишилось після стрес-тесту (2026-10-28)

Стрес-тест: ізольовані Postgres/Redis, синтетична мережа на 20 000 сайтів (800 серверів, 22 000 доменів, ~35 млн
рядків, 8,3 ГБ: місяць щогодинних uptime-перевірок, рік денних підсумків, 180 днів трафіку, 300 тис. задач, дані
всіх модулів). Виміряно кожен GET-ендпоінт (адмін і оператор 5 проєктів), кожну beat-задачу без мережі,
HTTP-навантаження на gunicorn 6×4. Виправлене — у `1267bc6` (перевірка доменів пропускала все після 60-го при
вичерпаному ліміті RDAP; Publishing tick 26 с → 0,2 с; розклад Internal Linking 13 с → 0,9 с; uptime без 38 000
порожніх UPDATE на годину; Dashboard 3,8 с → 1,1 с; N+1 у Link Placement). Висновок: 20 000 сайтів сервіс тримає.
Відкрите, від важливішого:

1. **Пам'ять хоста.** База на 20 000 сайтів ≈ 8,3 ГБ при 7 ГБ RAM: холодний запит читає з диска (перший Dashboard
   — 7 с). Для такої мережі — 16 ГБ RAM і `PG_SHARED_BUFFERS=2–4GB`, `PG_EFFECTIVE_CACHE_SIZE` ≈ 3/4 RAM у `.env`.
2. **Задачі довші за годину виконуються двічі.** Redis-брокер з `CELERY_TASK_ACKS_LATE=True` віддає непідтверджену
   задачу іншому воркеру через `visibility_timeout` (типово 1 год). Перевірку доменів обмежено 45 хв на прогін;
   решту довгих (великі Wayback-відновлення, AI-генерація, міграції) треба перевірити, або задати
   `CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": …}` довшим за найдовшу задачу.
3. **Списки без пагінації** (браузер малює тисячі рядків; на дроті стиснено, але рендер важкий):
   - `GET /api/costs/domains/` — 12,8 МБ, усі 22 000 доменів (Costs → Domains);
   - `GET /api/ai-generator/sites/` і `GET /api/link-placement/donors/` — по 1,9 МБ, 0,4 і 1,1 с;
   - Monitoring → «Expiring» (`summary()` в `apps/api/monitoring.py`): за 90 днів ≈ 5 000 доменів на 20 000;
   - `GET /api/interlinking/overview/` без `?site` — 630 КБ, кожен просканований сайт.

   Зробити: пагінація й пошук на сервері (як `monitoring/sites/`), лічильники — окремо в SQL, CSV — повним.
4. **Некешовані мережеві агрегати.** Під одночасним навантаженням вузьке місце — CPU Postgres (520 % при 25
   агресивних клієнтах, 64 rps на важкій суміші): Costs 0,5 с / 31 запит, Publishing 0,4 с / ~95 запитів на сторінку
   (N+1 у рядках: `ideas_left`, `at_risk`), Monitoring 0,4 с, Interlinking overview 0,25 с, Crawler 0,2 с. Для
   десятків операторів досить; для більшого — короткий спільний кеш, як у Dashboard (`cached_build`).
5. **Запис uptime-прогону** — ~1,4 мс на сайт (UPDATE сайту, INSERT перевірки, UPDATE дня, savepoint): ~30–50 с на
   годину на 20 000. Можна пакетно на `WRITE_BATCH`: `bulk_update` `last_health`, `bulk_create` перевірок, upsert
   `DailySiteStat` з `checks = checks + excluded.checks`.
6. **Дрібне:** CSV-експорти 6 с (domains, 22 000) і 11 с (redirects, 100 000) — майже все в Python; файловий
   менеджер на недоступному сервері тримає потік gunicorn до 120 с (`servers/<id>/files/`).

Не перевірялося синтетикою: справжні HTTPS-проби, SSH-збір трафіку й аудит, зовнішні API (Claude, реєстратори,
archive.org, RDAP-сервери реєстрів — чи приймають вони 60 запитів/хв), диск Wayback-сайтів.

## M. Website Migration: що залишилось (стан на 2026-10-24)

Архітектура і зроблене — у [`MIGRATION.md`](MIGRATION.md). Етапи 1, 2, 3a, 3b закомічено з `[skip ci]`
(`3a018e4`, `ad88e8b`, `f40086e`, `0f40515`), етап 4 — `4dfa7d1`. Усе задеплоєно 2026-10-26 (з дозволу
замовника), рендерер увімкнено в `.env` (`COMPOSE_PROFILES=renderer`, `MIGRATION_RENDERER_URL`).

### M1. Етап 4: ізольований рендеринг JS-сторінок

Зроблено й задеплоєно 2026-10-26; ізоляцію перевірено наживо (результати — у `MIGRATION.md`, етап 4). У
Dockerfile рендерера довелося додати `pip install playwright==1.48.0`: образ має браузери, але не пакет.

Що написано:
- `deploy/renderer/proxy.py`: єдиний вихід рендерера назовні, HTTP/CONNECT-проксі. Ім'я резолвиться в проксі;
  дозволено, лише якщо **всі** адреси публічні (`is_global`); з'єднання йде на перевірену адресу; порти 80, 443,
  8080, 8443; тунель живе до 90 с. Лише стандартна бібліотека.
- `deploy/renderer/server.py`: Chromium через Playwright, `POST /render {"url"}` → `{status, url, html, requests,
  blocked}`. Кожен запит сторінки перевіряється (`request_allowed`: лише http/https/ws/data/blob, без літеральних
  приватних IP і локальних імен, не більше 400 запитів на сторінку). Service workers, завантаження, pop-up і
  діалоги вимкнено; новий context на сторінку; браузер перезапускається кожні 50 сторінок; один рендер за раз
  (sync API Playwright тримається одного потоку). `GET /healthz`.
- `deploy/renderer/Dockerfile.renderer` (`mcr.microsoft.com/playwright/python:v1.48.0-jammy`, користувач
  `pwuser`) і `Dockerfile.proxy` (`python:3.12-slim`, `nobody`). Код вбудовано в образ, без томів.
- `docker-compose.yml`: сервіси `renderer` і `render-proxy` у profile `renderer` (без
  `COMPOSE_PROFILES=renderer` не запускаються). Мережа `render` `internal: true` (у ній renderer, render-proxy,
  worker-wayback), мережа `egress` — лише для render-proxy. Обидва `read_only`, `cap_drop: ALL`,
  `no-new-privileges`, ліміти: renderer — 1 CPU, 1 ГБ RAM, 256 процесів; proxy — 0,5 CPU, 128 МБ, 64 процеси.
  У worker-wayback додано `networks: [default, render]`.
- `config/settings.py`: `MIGRATION_RENDERER_URL` (порожній — вимкнено), `MIGRATION_RENDER_TIMEOUT` = 60 с.
- `apps/migration/render.py`: клієнт. Перевіряє адресу (http(s), власний хост джерела, публічний), рахує HTML у
  ліміти джоби, відмовляє, якщо сторінка пішла на інший хост. `static()` прибирає `<script>` (крім JSON-LD).
  `TRANSPORT_OVERRIDE` для тестів.

План (✅ — зроблено):
1. ✅ **Модель:** поле `MigrationJob.render_js` (bool, default False) і міграція `0006_render_js`.
2. ✅ **`source.crawl`:** якщо `job.render_js and render.enabled()`, то після звичайного `fetcher.get` (статус,
   content-type, перевірки) — `fetcher._pace()`, `render.render(job, url)`. У знімок зберігається `static(html)`
   рендереної сторінки, посилання для черги беруться з рендереного HTML. Якщо рендер не вдався, зберігається
   звичайний HTML, а помилка йде в `MigrationPage.error` з префіксом `render:`, щоб сторінка не падала. У звіт
   (`job.analysis["render"]`): скільки сторінок відрендерено, скільки скриптів прибрано, заблоковані запити (до 50).
3. ✅ **`source.analyze`:** якщо `js_rendered` і рендеринг вимкнено, у `will_not_move` додати «pages written by
   JavaScript (turn on rendering)»; у `analysis` — `renderer_available: render.enabled()`.
4. ✅ **`services.start`:** параметр `render_js` (відмова, якщо `render.enabled()` false). API `migration_start` і
   `migration_settings` (PATCH `render_js`) і поле в `job_json`. Доступність рендерера — `GET /meta/`
   (`migration_renderer`) і `GET /sites/<id>/migration/` (`renderer`).
5. ✅ **UI:** у `NewSiteModal` (`pages/Sites.tsx`) і `MigrationTab.tsx` — перемикач «Render pages written by
   JavaScript (isolated browser)»; показувати, лише коли рендерер доступний (`analysis.renderer_available` або поле
   в `GET /migration/`). Попередження, що скрипти з рендереної копії прибираються (копія статична). Типи в `api.ts`.
6. ✅ **Тести** (`tests/test_migration.py` і новий `tests/test_renderer.py`):
   - `proxy.allowed`: 127.0.0.1, 10.x, 172.16.x, 192.168.x, 169.254.169.254, `::1`, `localhost`, порт 22 — відмова;
     публічний IP — дозвіл (monkeypatch `socket.getaddrinfo`); ім'я з однією приватною адресою серед публічних —
     відмова; `target_of` для CONNECT і absolute-URI.
   - `server.request_allowed` (імпорт файлу через `importlib`, з підміною модуля `playwright`): file:, ftp:,
     `http://10.0.0.1/`, `http://localhost:8000/`, `http://intranet/` — ні; `https://cdn.example.com/x.js`, data: — так.
   - `render.render` з `TRANSPORT_OVERRIDE`: чужий хост і перехід на інший хост — відмова; ліміт розміру;
     `static()` прибирає скрипти, але лишає JSON-LD.
   - crawl з `render_js` (рендерер підмінено): у знімку рендерений DOM без скриптів, нові посилання з нього
     обійдено; помилка рендера — звичайна сторінка з `render:` в error.
7. ✅ **Перевірка ізоляції наживо** (після дозволу на деплой, `COMPOSE_PROFILES=renderer`, `docker compose up -d
   renderer render-proxy`): з контейнера renderer `curl` на `db:5432`, `web:8000`, `10.0.60.11`,
   `169.254.169.254`, `172.31.250.1` — недосяжні; через проксі на приватні адреси — 403; на публічний сайт — 200;
   `docker inspect` — жодних секретів у env і жодних томів. Записати результати в `MIGRATION.md`.
8. ✅ **Документація:** `MIGRATION.md`, розділ 7 і етап 4 — ✅ з описом; як увімкнути: `.env` →
   `COMPOSE_PROFILES=renderer`, `MIGRATION_RENDERER_URL=http://renderer:8080`. Образ Playwright важить ~1,5 ГБ:
   перша збірка на сервері довша.
9. ✅ Ruff, `makemigrations --check`, `check_migrations.py`, повний pytest, `tsc`; коміт з `[skip ci]` — **лише з
   дозволу**.

### M2. Після деплою міграції (етапи 1–4)

- Зібрати frontend (`npm run build`) і пройти вручну в браузері: New Site → Migrate a website → Scan/Import →
  Rules → Translation (Estimate, Translate and build, Review) → AI Rewrite (Rewrite, Accept) → Old → new addresses →
  Approve → Launch. Досі UI перевірено лише `tsc`.
- e2e-тест (`e2e/`) на шлях міграції з фейковим джерелом і `AIGEN_PROVIDER=fake` — поки немає.
- Деплой: міграції `site_migration` 0001–0005(6), `aigen` 0018, `sites` 0007 — лише додають (перевірено
  `check_migrations.py`). Промпти `migration_translate` / `migration_rewrite` засіваються міграцією 0004.

### M3. Відомі обмеження (свідомі рішення або на потім)

- Правило доменної заміни (етап 2) переписує абсолютні посилання сайту на самого себе на новий домен ще до cleanup,
  тож у Preview такі посилання ведуть на живий новий домен, а не всередину прев'ю. На задеплоєному сайті все
  працює. Виправлення: застосовувати доменні правила до власних абсолютних URL після `process_site`, або
  передавати новий домен у `Scope.site_hosts`.
- Рендерена копія JS-сторінки статична (скрипти прибрано): меню й віджети, які малює JS, не інтерактивні.
- Переклад: слова в зображеннях, SVG-текст, тексти всередині JS не перекладаються; блок, де Claude загубив
  плейсхолдер, лишається мовою оригіналу (є у звіті, виправляється в Review the translation).
- Перемикач мов — маленька фіксована плашка з inline-стилем; власного дизайну під тему сайту немає.
- Translation Memory спільна для всіх міграцій (ключ — хеш точного тексту): тексти одного проєкту можуть
  повторно використовуватися в іншому, якщо збігаються дослівно. Якщо треба розділити — додати `project` у ключ.

## 1. Site Translator для Wayback-сайтів — відкрите рішення замовника

Для AI-сайтів мову вже можна додати (Content → ⋯ → Add a language, `apps/aigen/services/locales.py`).
Для відновлених сайтів переклад означає копії сторінок під `/pl/` з перекладеним текстом. Перемикач і hreflang
довелося б вбудовувати в чужу верстку, а таке вбудовування ризикує стати слідом мережі. Якщо робити, то як
накладання на збірку (як `apps/cms/overlay.py` чи Link Placement) з перекладеними текстовими вузлами в БД, без
маркерів у HTML.

## 2. Бекапи поза хостом — найважливіше з інфраструктури

Дампи БД зараз лежать лише на тому ж хості (`backup` у docker-compose, перевірка `check_backups`). Потрібно:
- копія поза хостом (S3-сумісне сховище або інший сервер) з шифруванням;
- регулярна перевірка відновлення з копії;
- алерт, якщо копія застаріла.

## 3. Мережа: розподіл сайтів і автоперенос

На проді один сервер (`pbonica-node-1`, власний, через Cloudflare Tunnel, місткість 6) і один акаунт Cloudflare.
Тому всі сайти потрапляють на один сервер, в один акаунт і з однією парою NS (`aspen` + `corey`), а автоперенос
(`apps/infra/failover.py`) переносити нікуди.
- **Додати 2–3 сервери** в різних провайдерів і ASN: власні або Vultr/DigitalOcean з `auto_provision` і платними
  операціями.
- **Додати 1–2 акаунти Cloudflare** (Providers → DNS). Сервер через тунель — у тому ж акаунті, що й DNS його сайтів.
- **Задати обмеження** в Servers → Placement rules (наприклад, ≤ 2 сайти на /24 і на ASN) і годинник автопереносу.
- **Перевірити наживо:**
  - розподіл на реальному запуску кількох сайтів;
  - автозамовлення VPS у Vultr і DigitalOcean (код написано за документацією, на реальних акаунтах не перевірявся);
  - автоперенос з вимкненого сервера.
- **Ліміти API провайдерів зараз на тип, а не на акаунт:** стеля ~250–300 запусків на годину. Рішення: сімейство
  rate-limit `<тип>@<id акаунта>`, як у пулі проксі (`ratelimit.acquire(family, limit)` це вже вміє).

## 4. Перевірити наживо те, що написано за документацією

- **Пул проксі для Web Archive:**
  - додати проксі (Providers → Proxies) → Check: вихідна IP має відрізнятися від IP платформи;
  - відновити тестовий сайт і подивитись `requests_by_route` у лозі задачі;
  - заповнити `PLATFORM_PUBLIC_IP` у `.env` (без нього Check не помітить проксі, що нічого не проксіює);
  - при кількох проксі підняти `WAYBACK_WORKERS`.
- **Реєстратори:**
  - Namecheap і Dynadot — купівля, продовження, синхронізація;
  - Dynadot `set_renew_option` (автопродовження).
  - Hostinger продовжує лише в hPanel: це обмеження його API, а не платформи.

## 5. Операційні дрібниці

- Зняти тестове розміщення №1 на pclightning.com (казино-текст → `example.com`): Link Placement → Unpublish.
- `pbonica-node-1`: натиснути **Prepare**. Ansible прибере старий dev-ключ з root, дасть deploy-користувачу
  `caddy validate`, доступ до access-логів і новий `Caddyfile.j2` (`trusted_proxies`).
- Crawler Access: pclightning.com показано «не оновлений» — один Apply вирівняє.
- Мертві сторінки Wayback (soft 404 тощо) прибираються лише на нових відновленнях. Наявні сайти — за бажанням
  відновити наново.

## 6. Безпека (Low, з `SECURITY_AUDIT.md`)

- Окремий SSH-ключ на кожен сервер і forced command для deploy. Тепер кожна віддалена команда деплою — це
  `sh -s` зі скриптом, тож forced command означає набір іменованих операцій на вузлі (скрипт-диспетчер від
  Ansible) замість довільних скриптів. Перевірити це можна лише на живому вузлі після Prepare.
- Cloudflare-токени з мінімальними правами: які саме права потрібні, підказує форма провайдера (Providers → DNS).
  Створити такі токени може лише власник акаунта.

## 7. Сліди мережі (дрібні)

- Ім'я колишнього автора у видимому тексті відновленого сайту (підписи статей): прибирати вручну в Content.
  Метатеги автора (`author`, `article:author`, `twitter:creator`) тепер прибираються під час відновлення.
- Немає SPF/DMARC: якщо додавати, то з варіаціями.

## 8. Можна зробити згодом

- **Автоматичні сценарії** (зроблено лише «сервер лежить N годин → перенести»). Кандидати:
  - домен куплено → аналіз Wayback → якщо якість пройшла, запуск;
  - домен буде втрачено → продовжити, якщо дозволяє бюджет;
  - новий сайт live → черга розміщень з анкор-плану.

  Робити як перемикачі, що викликають наявні дії з тими самими перевірками, а не як конструктор workflow.
- **Crawler Access:**
  - симулятор мовчки ігнорує неіснуючі `source_ids`;
  - валідатор regex — лише наближення RE2 (надійніше `caddy validate` при збереженні);
  - verify перевіряє лише `/` і лише з однієї адреси.
- **Дрібниці:**
  - `launch_demo` падає при повторному запуску без `--brand`;
  - роль «оператор з доступом до файлів» не заведена;
  - «Audit all» серверів — клієнтський цикл (при сотнях серверів перевести у фонову задачу);
  - CPU на LXC показує хост (без lxcfs).
