# Base images by digest: the same bytes on every build (a newer patch release is taken by changing the digest).
FROM node:22.11.0-slim@sha256:f035ba7ffee18f67200e2eb8018e0f13c954ec16338f264940f701997e3c12da AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
RUN apt-get update && apt-get install -y --no-install-recommends rsync openssh-client \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.5@sha256:f459f6f73a8c4ef5d69f4e6fbbdb8af751d6fa40ec34b39a1ab469acd6e289b7 /uv /usr/local/bin/uv
# Caddy only to check a Crawler Access expression as the nodes compile it (Go's regexp), when the rule is saved
COPY --from=caddy:2.10.2@sha256:c3d7ee5d2b11f9dc54f947f68a734c84e9c9666c92c88a7f30b9cba5da182adb /usr/bin/caddy /usr/local/bin/caddy
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --group ops
# The collections are not in git (ansible/requirements.yml pins them): fetched before the tree is copied, so the
# layer stays cached until the pins change (Galaxy, or the same versions from GitHub when Galaxy is down).
COPY ansible/requirements.yml ansible/install_collections.py ansible/
RUN python ansible/install_collections.py
COPY . .
COPY --from=frontend /frontend/dist /app/frontend/dist
# Static files belong to the image (/app is not writable at run time); the key only lets settings load.
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput
# uid 1000: deploy.sh gives the SSH keys in secrets/ to this uid (file secrets keep the host's owner and mode)
RUN useradd -m -u 1000 app && mkdir -p /data && chown app /data
USER app
CMD ["gunicorn", "config.wsgi:application", "-b", "0.0.0.0:8000", "-w", "3"]
