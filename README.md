<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="110" />

# PBNify

**Від домену у вашому акаунті до живого, захищеного й моніторованого сайту — одним кліком.**

[Можливості](#можливості) · [Архітектура](#архітектура) · [Швидкий старт](#швидкий-старт) ·
[Продакшн](#продакшн) · [Тести](#тести) · [Документація](#документація)

<br />

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5-092E20?logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5-37814A?logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Mantine](https://img.shields.io/badge/Mantine-8-339AF0?logo=mantine&logoColor=white)
![Caddy](https://img.shields.io/badge/Caddy-2-1F88C0?logo=caddy&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-DNS%20%7C%20Tunnel-F38020?logo=cloudflare&logoColor=white)

</div>

---

## Що це

Консоль оператора мережі сайтів. PBNify бере домен, яким ви вже володієте, і доводить його до живого сайту:
відновлює контент з Web Archive, переносить наявний сайт або генерує новий через Claude, створює DNS-зону,
розміщує на сервері, видає HTTPS, стежить за аптаймом і сповіщає тих, кого це стосується.

Кожна дія — ідемпотентна задача з кроками й повтором. Платні та небезпечні операції вимкнені, доки їх явно не
дозволено.

<div align="center">

| 🧩 Django-застосунки | ✅ Тести | 🌐 Браузерні e2e | 📈 Перевірено на |
|:---:|:---:|:---:|:---:|
| **29** | **1 030** | **57** | **20 000** сайтів |

</div>

## Можливості

| | |
|---|---|
| 🚀 **Launch** | Власність у реєстратора → DNS і NS → вибір сервера → збірка → rsync → атомарне перемикання → HTTPS-перевірка |
| 🗂️ **Сайти й домени** | Масові дії, теги, проєкти, «вибрати всі за фільтром», CSV усього списку |
| 🖥️ **Сервери** | VPS або власна машина (Proxmox LXC), Ansible-налаштування, щоденний аудит безпеки, ресурси, файловий менеджер, Cloudflare Tunnel |
| 🧭 **Розміщення** | Автовибір сервера й акаунта DNS за правилами (/24, ASN, провайдер) з поясненням; автоперенос з лежачого сервера |
| 🕰️ **Wayback** | Аналіз CDX, вибір знімка без паркінгу й спаму, композитне відновлення, чистка трекерів і шкідливого коду |
| 🔁 **Міграція** | Живий сайт за URL → знімок → заміна бренду, переклад, AI Rewrite → Preview → затвердження ([докладно](docs/MIGRATION.md)) |
| 🤖 **AI Generator і SEO** | Claude пише план і тексти, HTML збирає платформа; конкуренти з DataForSEO, FAQ, кілька мов з hreflang |
| ✍️ **Редактори** | Content (текст і CSS будь-якого сайту), Visual Editor (блоки, компоненти, шаблони), AI Editor (зміна словами) |
| 📰 **Publishing** | N статей на місяць з розкидом дат, теми з підказок Google, внутрішні посилання, рев'ю за бажанням |
| 🔗 **Посилання** | Link Placement на акцептори, Internal Linking без AI, Redirect Manager з перевіркою графа й відкатом |
| 📊 **Нагляд** | Моніторинг і SSL, трафік і боти з логів Caddy, індексація Google, Crawler Access з A/B-експериментами |
| 🔔 **Сповіщення** | Дзвіночок, Telegram, email; дедуплікація, recovery, тихі години, дайджест, ескалація |
| 💸 **Costs** | Сервери, домени, проксі, Claude і DataForSEO в одному місці; бюджети й прогноз на 12 місяців |
| 👥 **Доступ** | Адмін і оператор, проєкти з передачею й шарингом, обов'язкова 2FA, аудит кожної дії |

## Архітектура

```mermaid
flowchart LR
    Operator((Оператор)) -->|HTTPS + 2FA| Proxy[Caddy]
    Proxy --> Web[Django + DRF<br/>React SPA]
    Web --> PG[(PostgreSQL)]
    Web --> Redis[(Redis)]
    Redis --> Workers[Celery workers]
    Workers -->|API| Providers[Реєстратори · Cloudflare<br/>Vultr · DigitalOcean]
    Workers -->|API| AI[Claude · DataForSEO]
    Workers --> WA[(Web Archive)]
    Workers -->|SSH · rsync · Ansible| Nodes[Ноди сайтів<br/>Caddy · nftables · cloudflared]
    Visitors((Відвідувачі)) --> Nodes
```

- **Консоль без приватних ключів.** Усе, що йде по SSH, виконує воркер, а `web` лише чекає відповіді.
- **Окремі черги:** `provisioning`, `deploy`, `generation`, `wayback`, `monitoring`, `traffic`, `notifications`.
  Масова генерація не голодить моніторинг, а лежачий Telegram не тримає деплой.
- **Ліміти API на кожен акаунт провайдера.** Пауза після 429 стосується лише того акаунта, який його отримав.
- **JS-сторінки міграції** рендерить ізольований Chromium без секретів. Назовні він ходить лише через проксі на
  публічні адреси.

## Швидкий старт

```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake          # fake-реєстратор, DNS, хостинг, шаблон
uv run python manage.py createsuperuser
(cd frontend && npm ci && npm run build)
uv run python manage.py runserver --noreload 0.0.0.0:8000
```

> [!TIP]
> `uv run python manage.py launch_demo my-brand.test` робить наскрізний fake-запуск. Фронтенд у режимі розробки:
> `cd frontend && npm run dev` (порт 5173, проксі на Django).

## Продакшн

Один скрипт розгортає все: на цьому хості чи на іншому, за IP або з доменом. Його можна запускати повторно: `.env`,
ключі в `secrets/` і дані зберігаються.

```bash
./deploy.sh                                          # цей хост, https://<IP>
./deploy.sh --domain pbnify.dev --allow 10.8.0.0/24  # з доменом і allowlist
./deploy.sh --host root@203.0.113.5 --domain pbnify.net --allow any
./deploy.sh --admin boss                             # перший адмін
```

Потрібні Docker із Compose, `openssl`, `ssh-keygen`, `curl` і вільні порти 80/443.

Оновлення з дампом бази й автовідкатом коду:

```bash
deploy/ci/server-deploy.sh <sha>
```

<details>
<summary><b>Сервіси Compose</b></summary>

<br />

| Сервіс | Роль |
|---|---|
| `proxy` | Caddy, єдиний з відкритими портами |
| `web` | gunicorn 6×4 |
| `db`, `redis` | PostgreSQL 16, брокер і кеш |
| `beat`, `migrate` | розклад і міграції (вони завершуються до старту воркерів) |
| `worker-*` | сім воркерів за чергами |
| `renderer`, `render-proxy` | ізольований Chromium для міграції (профіль `renderer`) |
| `backup` | щоденний `pg_dump`, 14 днів |

</details>

**Конфігурація** — у [`.env.example`](.env.example). Основне:
- `ADMIN_IP_ALLOWLIST` — звідки доступна консоль;
- `REQUIRE_2FA`;
- `PAID_OPERATIONS_ENABLED` — глобальний вимикач платних операцій;
- `RATE_LIMIT_*` — ліміти зовнішніх API на акаунт на хвилину;
- `PG_SHARED_BUFFERS` і `PG_EFFECTIVE_CACHE_SIZE` — для великих мереж.

## Тести

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -n 8                                   # SQLite
cd frontend && npx tsc --noEmit && npm run build
```

> [!IMPORTANT]
> Перед мерджем запускайте тести на PostgreSQL, як на проді: SQLite пропускає частину помилок.
> ```bash
> docker run -d --rm --name pbn-test-pg -e POSTGRES_USER=pbnify -e POSTGRES_PASSWORD=pbnify \
>   -e POSTGRES_DB=pbnify -p 127.0.0.1:55432:5432 postgres:16-alpine
> DATABASE_URL=postgres://pbnify:pbnify@127.0.0.1:55432/pbnify uv run pytest -n 8 -p no:cacheprovider
> docker stop pbn-test-pg
> ```

- **Зовнішні сервіси** в тестах замінено fake-адаптерами та записаними відповідями.
- **Ізоляція доступу.** `tests/test_isolation.py` перевіряє правило доступу кожного маршруту API. Новий маршрут
  без правила валить тести.
- **e2e.** Запустіть `deploy/ci/e2e-stand.sh <каталог>`, потім `pytest e2e/` у контейнері
  `mcr.microsoft.com/playwright/python:v1.48.0-jammy`.
- **CI** — [`.forgejo/workflows/ci.yml`](.forgejo/workflows/ci.yml): ruff, pytest на PostgreSQL, аудит
  залежностей, gitleaks, e2e, збірка образу з Trivy і cosign.

## Документація

| | |
|---|---|
| [`docs/TODO.md`](docs/TODO.md) | Що лишилось зробити, від найважливішого |
| [`docs/MIGRATION.md`](docs/MIGRATION.md) | Міграція сайтів: етапи, ізоляція рендерингу |
| [`docs/TRAFFIC.md`](docs/TRAFFIC.md) | Трафік і боти з логів Caddy |
| [`docs/NOTIFICATIONS.md`](docs/NOTIFICATIONS.md) | Notification Center |
| [`docs/AI_EDITOR_REPORT.md`](docs/AI_EDITOR_REPORT.md) · [`TODO`](docs/AI_EDITOR_TODO.md) | Редактори: що зроблено і що лишилось |
| [`docs/INTERNAL_LINKING_ENGINE_RELEASE_REPORT.md`](docs/INTERNAL_LINKING_ENGINE_RELEASE_REPORT.md) | Internal Linking Engine |
| [`docs/redirect-manager-status.md`](docs/redirect-manager-status.md) | Redirect Manager |
| [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md) | Аудит безпеки (OWASP Top 10, API Top 10) |

<details>
<summary><b>Структура репозиторію</b></summary>

```
apps/            Django-застосунки
config/          налаштування, Celery, URL
frontend/        React SPA (Vite, Mantine)
ansible/         роль site_node для нод сайтів
site_templates/  шаблони сайтів
tests/  e2e/     pytest і Playwright
deploy/          Caddyfile, renderer, CI-скрипти
deploy.sh        розгортання одним скриптом
```

</details>

## Стан і обмеження

> [!CAUTION]
> - **Не перевірено на реальних акаунтах:** Namecheap, Dynadot, Vultr і DigitalOcean (написано за документацією
>   API), а також пул проксі для Web Archive.
> - **Реальна мережа:** на проді один сервер сайтів і один акаунт Cloudflare, тож розподіл і автоперенос наживо не
>   перевірені. Масштаб 20 000 сайтів перевірено на синтетиці.
> - **Бекапи** бази лежать лише на тому ж хості, копії поза ним ще немає.
> - **CI/CD:** прод збирає образ сам, а не тягне перевірений з реєстру, бо реєстр із сервера недоступний.
> - **Visual Editor з асистентом** перевірено лише на fake-провайдері.
>
> Повний перелік — у [`docs/TODO.md`](docs/TODO.md).

<div align="center">
<br />
<sub>PBNify · внутрішня платформа · Django + React</sub>
</div>
