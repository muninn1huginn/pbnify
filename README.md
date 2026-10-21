<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="128" />

# PBNify

**Website automation for a network of sites — from a domain you own to a live, secured, monitored site in one click.**

Domains · DNS · servers · Wayback restoration · brand sites · deploys · HTTPS · uptime — one operator console.

<br />

<img src="https://skillicons.dev/icons?i=py,django,react,ts,vite,postgres,redis,docker,ansible,cloudflare,debian,linux&perline=12" alt="Technologies" />

<br /><br />

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.x-092E20?logo=django&logoColor=white)
![DRF](https://img.shields.io/badge/DRF-3.15-A30000?logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5.4-37814A?logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-5-646CFF?logo=vite&logoColor=white)
![Mantine](https://img.shields.io/badge/Mantine-7-339AF0?logo=mantine&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-core-EE0000?logo=ansible&logoColor=white)
![Caddy](https://img.shields.io/badge/Caddy-2-1F88C0?logo=caddy&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-DNS%20%7C%20Tunnel-F38020?logo=cloudflare&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9?logo=astral&logoColor=white)
![Ruff](https://img.shields.io/badge/Ruff-lint%20%2B%20format-D7FF64?logo=ruff&logoColor=black)
![pytest](https://img.shields.io/badge/pytest-156%20tests-0A9EDC?logo=pytest&logoColor=white)

</div>

---

## Зміст

- [Що це](#що-це)
- [Можливості](#можливості)
- [Архітектура](#архітектура)
- [Шлях запуску сайту](#шлях-запуску-сайту)
- [Модулі](#модулі)
- [Провайдери](#провайдери)
- [Безпека](#безпека)
- [Швидкий старт](#швидкий-старт)
- [Продакшн](#продакшн)
- [Конфігурація](#конфігурація)
- [Тести й якість](#тести-й-якість)
- [Структура репозиторію](#структура-репозиторію)

---

## Що це

PBNify — внутрішня платформа, що бере домен, яким ви вже володієте, і доводить його до живого сайту:
відновлює контент з Web Archive (або генерує брендований сайт), створює DNS-зону, ставить сайт на власний або
орендований сервер, видає HTTPS і стежить за аптаймом. Кожен крок — ідемпотентна задача з повтором; оператор
бачить усе в одній консолі, а небезпечні й платні дії вимагають явного підтвердження.

## Можливості

| | |
|---|---|
| 🌐 **Домени й сайти в одній вкладці** | Масове додавання доменів, «New site» з новим або наявним доменом, фільтри, масові Launch / Redeploy / Delete |
| 🕰️ **Відновлення з Wayback** | Аналіз CDX, автоматичний вибір знімка з відсіюванням паркінгу, спаму й інших власників, композитний знімок без змішування епох, докачка, звіт якості й ручне рев'ю |
| 🛡️ **Чистка спадщини** | Прибирає трекери, рекламу, форми, сторонні скрипти, archive.org-рештки; сканер шкідливого коду й SEO-спаму; режим «без JavaScript» |
| 🚀 **Launch одним кліком** | Перевірка власності в реєстратора → DNS-зона й NS → розміщення на сервері → збірка → rsync-деплой → атомарне перемикання релізу → HTTPS-перевірка |
| 🧭 **Розміщення з поясненням** | Автоматичний вибір сервера й DNS за правилами (ліміти сайтів на /24, ASN і провайдера, найменший спільний слід) з поясненням «чому», ручний вибір із попередженнями, DNS сам іде за Cloudflare Tunnel сервера |
| 🖥️ **Сервери** | VPS у провайдера або власна машина (Proxmox LXC тощо), «Test connection», вхід паролем лише для встановлення ключа, Ansible-налаштування й незалежний аудит |
| 🔒 **Cloudflare Tunnel** | Сайти за NAT без жодного відкритого вхідного порту (лише SSH) |
| 📈 **Моніторинг** | Щогодинні HTTPS-перевірки, аптайм і час відповіді, строк SSL, групування алертів, строки доменів, Telegram |
| 📊 **Дашборд** | Період 7/30/90 днів, KPI з порівнянням, графіки по днях, «Needs attention», стан безпеки |
| 🧹 **Повне видалення** | Сайт, DNS-зона, NS назад до реєстратора, сервер у провайдера, доступ платформи на власній машині — однією кнопкою |
| 💸 **Гроші під контролем** | Платні операції вимкнені за замовчуванням, бюджети по кошиках, журнал аудиту кожної покупки |

## Архітектура

```mermaid
flowchart LR
    Operator((Operator)) -->|HTTPS + 2FA| SPA[React SPA<br/>Mantine · TanStack Query]
    SPA -->|REST /api| Django[Django + DRF]
    Django --> PG[(PostgreSQL)]
    Django -->|enqueue| Redis[(Redis)]
    Redis --> Workers[Celery workers<br/>provisioning · deploy · wayback<br/>generation · monitoring]
    Beat[Celery beat] --> Redis
    Workers -->|API| Registrars[Registrars<br/>Hostinger · Namecheap · Dynadot]
    Workers -->|API| CF[Cloudflare<br/>DNS · Tunnel]
    Workers -->|API| Hosting[Hosting<br/>Vultr · DigitalOcean]
    Workers -->|CDX + raw| WA[(Web Archive)]
    Workers -->|Ansible · SSH · rsync| Nodes[Site nodes<br/>Caddy · nftables · fail2ban<br/>cloudflared]
    Visitors((Visitors)) -->|HTTPS| CF -->|tunnel or A/AAAA| Nodes
```

## Шлях запуску сайту

```mermaid
flowchart LR
    V[validate<br/>content + ownership] --> R[register_domain<br/>skip if owned]
    R --> Z[setup_dns_zone<br/>zone · NS · HTTPS]
    Z --> A[assign_server<br/>least loaded]
    A --> P[prepare_server<br/>Ansible + audit]
    P --> D[dns_records<br/>A/AAAA or tunnel CNAME]
    D --> B[build_and_upload<br/>rsync release]
    B --> X[activate<br/>atomic switch · Caddy]
    X --> H[health<br/>HTTPS 200 · SSL]
```

Кожен крок — окремий запис `JobStep` з лічильником спроб; падіння одного кроку не губить попередні, повторний
Launch продовжує з місця зупинки. Тимчасові збої (сервер ще завантажується, сертифікат ще не виданий) переходять у
«waiting» і повторюються самі.

## Модулі

| Модуль | Відповідальність |
|---|---|
| `apps/api` | REST API для SPA, дашборд, прев'ю в пісочниці, огляд сайту, перевірка провайдерів |
| `apps/core` | Задачі й кроки (jobs), журнал аудиту, бюджети й захист платних операцій, шифрування секретів, ліміти зовнішніх API, 2FA й блокування входу, IP-allowlist |
| `apps/domains` | Домени, реєстратори (адаптери), перевірка власності, повернення NS |
| `apps/dns` | DNS-провайдери: зони, записи, Always Use HTTPS, Cloudflare Tunnel, live-перевірка через DoH |
| `apps/infra` | Сервери, хостинг-адаптери, розміщення за ємністю, Ansible, аудит безпеки, перевірка з'єднання, видалення серверів |
| `apps/deploy` | Збірка й rsync-деплой, релізи й відкат, конфіг Caddy з CSP, health-check, видалення сайтів |
| `apps/pipeline` | Пайплайни Launch, переїзд на інший сервер чи DNS, підготовка сервера, масовий запуск |
| `apps/wayback` | CDX-індекс, вибір знімка й епох, планування файлів, завантажувач, постобробка, санітизація, сканер шкідливого коду, оцінка якості |
| `apps/sites` | Сайти, бренд-профілі, шаблони, контент-план і статті |
| `apps/builder` | Статичний білдер сайтів із бренд-профілю (Jinja), i18n |
| `apps/editorial` | Перевірені зовнішні джерела й партнери для редакційних посилань |
| `apps/monitoring` | Аптайм-перевірки, алерти, строки доменів |
| `frontend/` | SPA: Dashboard, Sites, Site detail (Overview / Wayback / Brand / Preview / Jobs), Jobs, Servers, Providers |
| `ansible/roles/site_node` | Налаштування ноди: оновлення, nftables, fail2ban, SSH лише ключі, автооновлення безпеки, Caddy, deploy-користувач, cloudflared |

## Провайдери

| Тип | Підтримка |
|---|---|
| Реєстратори | **Hostinger** (власні домени, NS), **Namecheap**, **Dynadot**, fake |
| DNS | **Cloudflare** (зони, записи, Tunnel, налаштування зони), fake |
| Хостинг | **Vultr**, **DigitalOcean**, **власний сервер** (будь-яка машина з SSH), fake |

Ключі вводяться на сторінці Providers і зберігаються зашифрованими (Fernet). Кнопка **Check** перевіряє доступ і
показує, яких прав бракує токену.

## Безпека

**Відвідувачі сайтів**
- Content-Security-Policy «лише власні файли» на кожному сайті: нічого не вантажиться з інших доменів і нікуди не
  відправляється, форми нікуди не постять, без плагінів і чужих фреймів; X-Frame-Options, Permissions-Policy, COOP.
- Dot-файли, дампи, бекапи, конфіги, ключі й архіви не потрапляють у реліз і не віддаються Caddy.
- Сканер відновлених сайтів: обфускований і packed `eval`, закодовані payload-и, майнери, редиректи на чужі сайти,
  приховані блоки спам-посилань; будь-яка знахідка — ручна перевірка перед Launch. ClamAV, якщо встановлений.
- Режим «Remove all JavaScript» → `script-src 'none'`; звіт про застарілі бібліотеки.

**Сервери**
- nftables (вхідне — лише SSH і веб; з тунелем — лише SSH), fail2ban, SSH тільки ключі, автооновлення безпеки.
- Ключ платформи працює лише з адреси платформи (`from=…,restrict`); незалежний аудит після кожного налаштування.

**Платформа**
- 2FA (TOTP) для операторів, обов'язкова в продакшні; блокування після 5 невдалих входів; Django admin — лише через той самий вхід.
- Сесії 12 год, продакшн не стартує з дефолтним `DJANGO_SECRET_KEY`, IP-allowlist для консолі.
- Прев'ю відновлених сайтів — у пісочниці (CSP `sandbox`, opaque origin) за короткоживучими підписаними URL.

## Швидкий старт

```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake                  # fake-реєстратор, DNS, хостинг, шаблон
uv run python manage.py createsuperuser
(cd frontend && npm ci && npm run build)
uv run python manage.py runserver --noreload 0.0.0.0:8000
```

> У режимі `CELERY_TASK_ALWAYS_EAGER` задачі виконуються всередині `runserver`: запускайте з `--noreload`, інакше
> автоперезавантаження обірве задачу. Відкладені повтори («waiting») без Celery самі не стартують — натисніть дію ще раз.
> Для деплою на справжні сервери поза Docker на машині платформи потрібні `rsync` і `openssh-client`.

Фронтенд у режимі розробки: `cd frontend && npm run dev` (http://localhost:5173, проксі `/api`, `/preview`, `/admin` на Django :8000).

Інші команди:

```bash
uv run python manage.py launch_demo my-brand.test             # наскрізний fake-запуск; результат у var/local_nodes/
RATE_LIMIT_ARCHIVE_ORG=60 WAYBACK_CONCURRENCY=3 WAYBACK_MAX_FILES=60 \
uv run python manage.py wayback_trial bam.gov girlshealth.gov # пробне відновлення з archive.org без деплою
```

## Продакшн

```bash
cp .env.example .env            # секрети, FIELD_ENCRYPTION_KEY, ADMIN_IP_ALLOWLIST, TRUSTED_PROXIES, REQUIRE_2FA
mkdir -p secrets
ssh-keygen -t ed25519 -N "" -C pbnify-deploy -f secrets/deploy_key   # або наявний ключ разом із .pub
ssh-keygen -t ed25519 -N "" -C pbnify-admin  -f secrets/admin_key
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

Два SSH-ключі, кожен лише там, де потрібен: **deploy** (користувач `deploy`: релізи, конфіги Caddy) є у
`worker-deploy` і `worker-provisioning`, **admin** (root або sudo-користувач: налаштування, аудит, видалення)
є лише у `worker-provisioning`. `web` бачить тільки публічні половини: усе, що ходить на сервери по SSH, він
доручає воркеру й чекає відповіді (`apps/core/remote.py`).

> Перехід з одного ключа: покладіть `secrets/admin_key{,.pub}` і перезапустіть Compose, потім натисніть
> **Prepare** на кожному сервері. Поки цього не зроблено, адмінські входи пробують і старий deploy-ключ; після
> Prepare на сервері лишається admin-ключ для root, а deploy-ключ — лише для користувача `deploy`.

Сервіси Compose: `web` (gunicorn), `worker-provisioning`, `worker-deploy`, `worker-generation`, `worker-wayback`,
`worker-monitoring`, `beat`, `db`, `redis`, `backup` (щоденний `pg_dump`).
Ansible-колекції: `ansible-galaxy collection install -r ansible/requirements.yml`.

Реальні покупки працюють лише за `PAID_OPERATIONS_ENABLED=true` **і** увімкненому прапорці у провайдера,
а купівля домену ще й потребує підтвердження оператора.

## Конфігурація

| Змінна | Призначення |
|---|---|
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Django |
| `DATABASE_URL`, `REDIS_URL` | PostgreSQL і Redis (черги, ліміти, лічильники входу) |
| `FIELD_ENCRYPTION_KEY` | Fernet-ключ для секретів у БД; для ротації `новий,старий`, потім `manage.py rotate_encryption_key` |
| `ADMIN_IP_ALLOWLIST` | Мережі (VPN/офіс), з яких доступна консоль |
| `REQUIRE_2FA` | Обов'язкова 2FA (за замовчуванням увімкнена поза DEBUG) |
| `SESSION_COOKIE_AGE` | Тривалість сесії, с (12 год) |
| `PAID_OPERATIONS_ENABLED` | Глобальний вимикач платних операцій |
| `PLATFORM_PUBLIC_IP` | Публічна IP платформи (білі списки провайдерів) |
| `PLATFORM_SSH_EXTRA_SOURCES` | Додаткові адреси, з яких ключ платформи може входити на сервери |
| `DEPLOY_SSH_USER`, `DEPLOY_SSH_KEY_PATH`, `DEPLOY_REMOTE_ROOT` | Деплой на ноди |
| `PBNIFY_DATA_DIR` | Каталог даних (ключі, архіви, збірки); старе `PBONICA_DATA_DIR` теж працює |
| `CELERY_TASK_ALWAYS_EAGER`, `RATE_LIMIT_BACKEND` | Режим розробки без Celery/Redis |
| `RATE_LIMIT_*`, `WAYBACK_*` | Ліміти зовнішніх API, налаштування відновлення |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Алерти в Telegram |

Повний перелік — у [`.env.example`](.env.example).

## Тести й якість

```bash
uv run pytest                                   # 156 тестів: пайплайни, провайдери, Wayback, безпека, API
uv run ruff check . && uv run ruff format --check .
cd frontend && npx tsc --noEmit && npm run build
```

Зовнішні сервіси в тестах замінені fake-адаптерами та записаними HTTP-відповідями; справжній archive.org,
Cloudflare чи реєстратор тести не викликають.

## Структура репозиторію

```
apps/                   Django-застосунки (див. «Модулі»)
config/                 налаштування, Celery, URL
frontend/               React SPA (Vite, Mantine), бренд у frontend/public/brand
ansible/                роль site_node і колекції
site_templates/         шаблони згенерованих сайтів
tests/                  pytest
docker-compose.yml      продакшн-стек
IMPLEMENTATION_PLAN.md  стан робіт і відкриті питання
```
