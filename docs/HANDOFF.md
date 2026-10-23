# Передача робіт: стан на 2026-10-23

Що зроблено за сесію, що в процесі й що лишилось. Усе зроблене, крім розділу «В процесі», задеплоєно на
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

## В процесі: пул проксі для завантажень з Web Archive

**Гілка:** `wip/egress-proxies` (не в `main`, не задеплоєно).

**Навіщо.** Відновлення впирається в ліміт запитів до archive.org (~1 запит/с з однієї IP): завантаження —
93 % часу. Кожен проксі — окрема IP зі своїм лімітом, тож 5 проксі дають ~5× швидкість.

### Архітектура (зроблено в гілці)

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

### Що лишилось доробити (по кроках)

1. **API провайдерів** (`apps/api/providers.py`):
   - додати `"proxy": EgressProxy` у `KINDS`;
   - `CREDENTIAL_FIELDS["http"|"https"|"socks5"]` = `host` (не секрет, обов'язкове), `port` (не секрет,
     обов'язкове), `username`, `password` (секрет);
   - `EDITABLE["proxy"] = ["is_active", "purposes", "requests_per_minute"]`;
   - у `_serialize` для `proxy` повертати `purposes` і `requests_per_minute`;
   - у `_usage()` додати ключ `"proxy": {}`;
   - у `_health` для `proxy` — `ok`/`failing` за `last_check`;
   - `provider_check` уже працює через `adapter().verify()`.
2. **UI** (`frontend/src/pages/Providers.tsx`, `frontend/src/api.ts`):
   - `ProviderKind` += `"proxy"`; `SECTIONS`, `KIND_LABEL`, `KIND_ICON` (наприклад, `IconWorldShare`);
   - фільтр видів (рядок з `["registrar","dns","hosting"]`) і `SegmentedControl` видів;
   - `EditModal`: для `proxy` не показувати `paid_operations_enabled`; показати `MultiSelect` призначень і
     `NumberInput` для `requests_per_minute`;
   - картка-зведення секції (близько рядка 325): кількість активних проксі.
3. **Тести** (`tests/test_egress.py`):
   - `routes_for`: без проксі → `direct`; з активними → по маршруту на проксі; неактивні й неповні
     пропускаються;
   - `AsyncPool.acquire` чергує маршрути й поважає `per_minute`; маршрут на відпочинку пропускається;
   - `archive_get` через `MockTransport`: 429 відправляє на відпочинок лише один маршрут, наступний запит іде
     іншим;
   - `proxy_url` кодує логін і пароль; `scrub` їх прибирає;
   - `EgressProxy.clean`: порт, хост, невідоме призначення;
   - правила доступу в `tests/test_isolation.py`, якщо з'являться нові маршрути (з `KINDS` нові не
     з'являються).
4. **docker-compose.** `worker-wayback`: `-c ${WAYBACK_WORKERS:-2}`, щоб паралельних відновлень могло бути
   стільки, скільки проксі. Додати в `.env.example`.
5. **Документація.** Розділ у README («Провайдери» → проксі; «Конфігурація» → `WAYBACK_MAX_CONCURRENCY`,
   `WAYBACK_WORKERS`).
6. **Перевірка.** Повний `pytest`, `ruff`, `tsc`/`npm run build`, деплой; додати 1 проксі в консолі → Check
   (вихідна IP ≠ IP платформи) → відновити тестовий сайт → у лозі задачі `requests_by_route`.
7. **Влити гілку в `main`.**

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
