# pbonica

Pbonica — бюті-мережа: внутрішня платформа керування мережею брендованих косметичних сайтів (Django + Celery + PostgreSQL + Redis + Ansible + Caddy).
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
