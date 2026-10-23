# Передача робіт: стан на 2026-10-23

Що зроблено за сесію, що в процесі й що лишилось. Усе зроблене задеплоєно на
https://10.0.60.11 і запушено в `main`.

## Зроблено й задеплоєно

| Тема | Коміт | Документація |
|---|---|---|
| Link Placement: звичайні dofollow-посилання, без `rel="sponsored"` і позначки | `283cf0a`… | — |
| Notification Center (дзвіночок, Telegram, email, правила, retry, ескалація) | `88bfb19` | [`NOTIFICATIONS.md`](NOTIFICATIONS.md) |
| Header: дзвіночок + одне меню акаунта | `498224b` | — |
| Продуктивність (2 тис. і 20 тис. сайтів): N+1, індекси, кеш Dashboard, Monitoring сторінками, retention задач, gunicorn 6×4 | `3f060f3`, `262827e`, `d9ae750` | README → «Продуктивність і масштаб» |
| Аудит OWASP: обхід 2FA, react-router, open redirect, права `.env`, CSP консолі, login CSRF, аудит входів | `72c13e7`, `78c8cc4` | [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md) |
| Бекапи БД були порожні: надійний цикл + алерт `system.backup_missing` | `6fb6fa6` | — |
| Живі сайти: немає маркерів платформи (`data-lp`, `pbnify-placement`), немає `<aside>`, абзац копіює форму сусіднього; заголовки безпеки рандомізовані на сайт | `d029537`, `9f6bf2d` | [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md) |
| README оновлено повністю | `2abe006` | [`../README.md`](../README.md) |
| Cost Center: реєстр витрат `Charge` (покупки, сервери, кожен виклик Claude і DataForSEO), бюджети на 4 види, API в Overview, вкладка Usage, вартість проксі | `0f3e273` | README → «Infrastructure Cost Center» |
| Content Manager: один редактор для Wayback і AI-сторінок (TipTap + HTML), ревізії, прев'ю, публікація без слідів на сайтах | див. `git log -- apps/cms` | README → «Content Manager» |
| Domain Health & Renewal у Costs → Domains: RDAP-перевірка, продовження, автопродовження, алерти з урахуванням автопродовження | див. `git log -- apps/domains` | README → «Infrastructure Cost Center» |
| Автоперенос: сервер лежить N годин → його сайти переносяться (move_site) на сервер, який вибрав би запуск; старі копії прибираються, коли сервер повернеться. Вимкнено, доки не задано N | див. `git log -- apps/infra/failover.py` | README → Модулі |

## Пул проксі для завантажень з Web Archive

**Стан:** влито в `main` (`faa8bd8`), задеплоєно (міграція `infra/0015_egress_proxy` застосована). Бракує
лише перевірки на справжньому проксі (див. нижче).

**Навіщо.** Відновлення впирається в ліміт запитів до archive.org (~1 запит/с з однієї IP): завантаження —
93 % часу. Кожен проксі — окрема IP зі своїм лімітом, тож 5 проксі дають ~5× швидкість.

### Архітектура

```
routes_for("archive_org")  ──▶  [Route(proxy 1), Route(proxy 2), …]  або  [Route(direct)]
        (sync, БД)                         │
                                           ▼
cdx.new_client(routes) = AsyncPool ──acquire()──▶ наступний маршрут з вільним лімітом (round robin)
                                           │
archive_get(pool, url) ──▶ 429 / збій проксі ──▶ pool.rest(route): відпочиває лише цей маршрут
```

- **`apps/infra/models.py` → `EgressProxy`.** Поля:
  - `name`;
  - `api_type` — протокол: http, https, socks5;
  - `credentials` — `{host, port, username, password}`, зашифровані;
  - `is_active`;
  - `purposes` — список призначень, поки `["archive_org"]`;
  - `requests_per_minute` — 60 за замовчуванням;
  - `last_check`.

  Міграція `infra/0015_egress_proxy`.
- **`apps/infra/egress.py`:**
  - `PURPOSES` — реєстр призначень. Щоб пустити через пул інші вихідні запити (наприклад, SEO), досить додати
    призначення тут і використати `AsyncPool` там.
  - `Route` — маршрут; його `key` водночас є сімейством rate-limit (`archive_org@proxy:<id>`).
  - `routes_for(purpose)` — активні проксі для призначення, а якщо їх немає — пряма адреса платформи. Читає
    БД, тож викликається до event loop.
  - `AsyncPool` — по одному httpx-клієнту на маршрут; `acquire()` з round robin за наявним бюджетом,
    `rest()` — cooldown одного маршруту (спільний для всіх воркерів через Redis); `sent` — статистика запитів.
  - `ProxyAdapter.verify()` — Check для консолі: CDX-запит через проксі й вихідна IP (через Cloudflare trace),
    помилка, якщо вихідна IP = `PLATFORM_PUBLIC_IP`.
  - `scrub()` — прибирає логін і пароль із текстів помилок.
- **`apps/core/ratelimit.py`.** `acquire(family, limit=None)` — явний ліміт для сімейств, яких немає в
  `API_RATE_LIMITS`.
- **`apps/wayback/cdx.py`.**
  - `new_client(routes)` повертає `AsyncPool`.
  - `archive_get` бере маршрут на кожен запит; 429 і `TransportError` проксі відправляють на відпочинок
    лише цей маршрут, а повтор іде іншим.
  - `TRANSPORT_OVERRIDE` (тести) і далі працює.
- **`apps/wayback/downloader.py` і `services.py`.**
  - Маршрути читаються до event loop.
  - Паралельність завантаження = `WAYBACK_CONCURRENCY × кількість маршрутів`, але не більше
    `WAYBACK_MAX_CONCURRENCY` (24, `config/settings.py`).
  - Результат завантаження містить `requests_by_route`.
- **Залежність:** `httpx[socks]` (`socksio`) у `pyproject.toml`/`uv.lock`.
- **Без проксі поведінка не змінилась.** Тести Wayback (71) зелені.

### Консоль і API

- Providers → **Proxies**: четвертий вид провайдера (`KINDS["proxy"]` у `apps/api/providers.py`). Поля
  `host`, `port`, `username`, `password` (пароль write-only), призначення (`purposes`) і `requests_per_minute`.
- Операторам (не адмінам) проксі в списку провайдерів не показуються.
- Помилки Check проходять через `scrub()`: логін і пароль проксі не потрапляють у `last_check`.
- `WAYBACK_WORKERS` (docker-compose, 2 за замовчуванням) — скільки відновлень іде одночасно.
- Тести: `tests/test_egress.py`.

### Що лишилось

1. **Перевірка на справжньому проксі.** Додати проксі в консолі → Check (вихідна IP ≠ IP платформи) → відновити
   тестовий сайт → у лозі задачі `requests_by_route`.
2. **`PLATFORM_PUBLIC_IP` у `.env` порожній.** Без нього Check не може відрізнити проксі, що нічого не
   проксіює (вихідна IP = IP платформи). Заповнити.
3. Коли проксі буде кілька, підняти `WAYBACK_WORKERS` у `.env` приблизно до їх кількості.

## Відкриті питання (поза проксі)

- **Бекапи лише на тому ж хості.** Потрібна копія поза хостом (S3 або інший сервер) і регулярна перевірка
  відновлення. Найважливіше з відкритого.
- **Ліміти API провайдерів на тип, а не на акаунт.** Стеля ~250–300 запусків сайтів на годину. Рішення — той
  самий принцип, що в пулі проксі: сімейство rate-limit = `<тип>@<id акаунта>`, `acquire(family, limit)`
  уже це вміє.
- **Однакова пара NS Cloudflare на всіх сайтах** (`aspen` + `corey`) — розподіляти сайти між акаунтами
  Cloudflare.
- **Тестове розміщення #1 на pclightning.com** (казино → `example.com`) — зняти через Unpublish.
- **Low з аудиту:** React Router 7, Vite мажорно, DNS rebinding у SSRF-захисті, пароль на Redis, `defusedxml`,
  throttling API; див. [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md).
- **Дрібні сліди:** ім'я колишнього автора на відновленому сайті, однаковий коментар у `robots.txt`, немає
  SPF/DMARC (якщо додавати, то з варіаціями).
