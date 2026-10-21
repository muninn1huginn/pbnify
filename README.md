# pbonica

Pbonica — внутрішня платформа керування мережею брендованих косметичних сайтів (Django + Celery + PostgreSQL + Redis + Ansible + Caddy).
Стан робіт описано в [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

## Локальна розробка (fake-режим, без платних викликів)
```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake                   # fake-реєстратор, DNS, хостинг, шаблон
uv run python manage.py launch_demo my-brand.test   # наскрізний запуск одного сайту
uv run python manage.py createsuperuser && uv run python manage.py runserver   # адмінка: /admin/
```
Результат fake-деплою з'явиться у `var/local_nodes/<server>/sites/<domain>/current`.

Для деплою на справжні сервери поза Docker на машині платформи потрібні `rsync` і `openssh-client`.
У режимі `CELERY_TASK_ALWAYS_EAGER` задачі виконуються всередині процесу `runserver`: запускайте його з `--noreload`,
інакше автоперезавантаження після правки коду обриває задачу, що виконується; відкладені повтори (крок «чекати»)
самі не стартують — натисніть Launch/Restore ще раз.

## Frontend (React SPA)
The operator UI is a React + TypeScript app in `frontend/` talking to the REST API under `/api/`.
Django admin stays available at `/admin/` for low-level edits.

```bash
cd frontend && npm ci
npm run dev        # http://localhost:5173, proxies /api, /preview, /admin to Django on :8000
npm run build      # production build into frontend/dist, served by Django at /
```
Previews of restored/built sites are served sandboxed (CSP `sandbox`, opaque origin) via short-lived
signed URLs, so scripts from archived pages cannot reach the operator session or the API.

## Відновлення з Wayback (етап 2)
1. Створіть Site з типом «Міграція архіву» і запустіть «Аналіз метаданих» у Wayback-плані (вибір знімка без викачки).
2. Запустіть дію «Відновити», перегляньте звіт якості, далі звичайний «Запустити» для сайту.

Пробний прогін списку доменів (реальний archive.org, без деплою):
```bash
RATE_LIMIT_ARCHIVE_ORG=60 WAYBACK_CONCURRENCY=3 WAYBACK_MAX_FILES=60 \
uv run python manage.py wayback_trial bam.gov girlshealth.gov ...
```

## Тести й лінтер
```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## Продакшн
```bash
cp .env.example .env              # заповнити секрети, FIELD_ENCRYPTION_KEY, ADMIN_IP_ALLOWLIST
mkdir -p secrets && cp ~/.ssh/pbonica_deploy secrets/deploy_key
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```
Ключі провайдерів вводяться в адмінці й зберігаються зашифровано.
Реальні покупки працюють лише за `PAID_OPERATIONS_ENABLED=true` **і** увімкненому прапорці `paid_operations_enabled` у провайдера;
купівля домену також потребує підтвердження оператора.
Сервери налаштовуються роллю `ansible/roles/site_node`; колекції встановлюються командою `ansible-galaxy collection install -r ansible/requirements.yml`.
