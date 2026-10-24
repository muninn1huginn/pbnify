FROM node:22.11.0-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
RUN apt-get update && apt-get install -y --no-install-recommends rsync openssh-client \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --group ops
# The collections are not in git (ansible/requirements.yml pins them): fetched before the tree is copied, so the
# layer stays cached until the pins change; three tries, since Galaxy now and then answers 500.
COPY ansible/requirements.yml ansible/requirements.yml
RUN for i in 1 2 3; do ansible-galaxy collection install -r ansible/requirements.yml -p ansible/collections && exit 0; sleep $((i * 10)); done; exit 1
COPY . .
COPY --from=frontend /frontend/dist /app/frontend/dist
# Static files belong to the image (/app is not writable at run time); the key only lets settings load.
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput
# uid 1000: deploy.sh gives the SSH keys in secrets/ to this uid (file secrets keep the host's owner and mode)
RUN useradd -m -u 1000 app && mkdir -p /data && chown app /data
USER app
CMD ["gunicorn", "config.wsgi:application", "-b", "0.0.0.0:8000", "-w", "3"]
