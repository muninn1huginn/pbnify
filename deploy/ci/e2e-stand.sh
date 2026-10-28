#!/usr/bin/env bash
# A throwaway PBNify for the browser tests (e2e/): fake providers, SQLite, eager tasks, three deployed demo sites,
# the AI Generator's sites (kava.test, chai.test, sik.test: generated, their domains bought in the fake registrar
# "fr") and the users the tests sign in as. Serves on 127.0.0.1:8000 in the background; the frontend must be built.
#   deploy/ci/e2e-stand.sh <state dir>
set -euo pipefail

state=${1:?usage: e2e-stand.sh <state dir>}
cd "$(dirname "$0")/../.."
mkdir -p "$state"
key="e2e-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
export DJANGO_SECRET_KEY="$key" DJANGO_DEBUG=1 \
	PBNIFY_DATA_DIR="$state/data" DATABASE_URL="sqlite:///$state/db.sqlite3" AIGEN_PROVIDER=fake \
	CELERY_TASK_ALWAYS_EAGER=1 REQUIRE_2FA=0 RATE_LIMIT_BACKEND=memory DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost \
	AIGEN_STOCK_PROVIDER=fake AIGEN_IMAGE_PROVIDER=fake

uv run python manage.py migrate -v0
for site in one.test two.test three.test; do
	uv run python manage.py launch_demo "$site" --brand "Notes of $site" | tail -n 1
done
uv run python manage.py shell -c "
from decimal import Decimal
from django.contrib.auth.models import Permission, User
from apps.domains.models import Domain, Registrar
from apps.pipeline.launch import approve_purchase
from apps.sites.models import Site, Template
User.objects.create_superuser('e2e', password='e2e-pass-123')
User.objects.create_superuser('aiadmin', password='ai-admin-pass-1')
User.objects.create_user('aiop', password='ai-op-pass-1', is_staff=True)
User.objects.create_user('aieditor', password='ai-editor-pass-1', is_staff=True).user_permissions.add(
    Permission.objects.get(codename='approve_content'))
fr = Registrar.objects.create(name='fr', api_type='fake')
for name in ('kava.test', 'chai.test', 'sik.test'):
    domain = Domain.objects.create(name=name, registrar=fr)
    approve_purchase(domain, None, Decimal('15'))
    Site.objects.create(domain=domain, kind=Site.Kind.GENERATED, template=Template.objects.first(), locale='uk')
# a restored site with two pages, for the Content editor and the AI Editor (e2e/test_ai_editor.py)
from apps.wayback.models import WaybackSnapshotPlan
old = Domain.objects.create(name='old.test', registrar=fr, source=Domain.Source.OWNED)
site = Site.objects.create(domain=old, kind=Site.Kind.WAYBACK)
plan = WaybackSnapshotPlan.objects.create(site=site, source_host='old.test', output_dir='restored',
                                          review_status=WaybackSnapshotPlan.Review.PASSED)
(plan.output_path / 'about').mkdir(parents=True)
(plan.output_path / 'index.html').write_text('<html><head><title>Old Glow</title></head><body><main>'
    '<h1>Old Glow</h1><p>Skin care since 2009.</p><p>Second paragraph.</p><ul><li>Serums</li></ul></main></body></html>')
(plan.output_path / 'about' / 'index.html').write_text('<html><head><title>About</title></head><body><main>'
    '<h1>About</h1><p>A small team.</p></main></body></html>')
# a restored, launched site whose night cream page no page links to, for Internal Linking (e2e/test_interlinking.py)
from apps.core.jobs import create_job, run_job
links = Site.objects.create(domain=Domain.objects.create(name='links.test', registrar=fr, source=Domain.Source.OWNED),
                            kind=Site.Kind.WAYBACK)
plan = WaybackSnapshotPlan.objects.create(site=links, source_host='links.test', output_dir='restored',
                                          review_status=WaybackSnapshotPlan.Review.PASSED)
pages = {'index.html': ('Links | Skin care', '<h1>Skin care notes</h1><p>We test serums and creams.</p>'),
         'night-cream/index.html': ('Night cream for dry skin | Links', '<h1>Night cream for dry skin</h1>'
                                    '<p>A night cream for dry skin repairs the barrier.</p>'),
         'hydration/index.html': ('Hydration | Links', '<h1>Hydration</h1><p>At night, a rich night cream for dry '
                                  'skin locks in water.</p>')}
for rel, (title, body) in pages.items():
    (plan.output_path / rel).parent.mkdir(parents=True, exist_ok=True)
    nav = '<nav><a href=\"/\">Home</a> <a href=\"/hydration/\">Hydration</a></nav>'
    (plan.output_path / rel).write_text(f'<html><head><title>{title}</title></head><body><header>{nav}</header>'
                                        f'<main>{body}</main></body></html>')
assert run_job(create_job('launch_site', links).pk).status == 'succeeded'
"
# a migrated site (e2e/test_migration.py): imported here from a fake old site, as the unit tests do it; the stand's
# server crawls nothing (only public addresses, and the stand has none to reach), it builds from this snapshot
uv run python manage.py shell -c "
import httpx
from django.contrib.auth.models import User
from apps.core import http
from apps.domains.models import Domain, Registrar
from apps.migration import services, source
from apps.sites.models import Site, Template
head = '<link rel=\"stylesheet\" href=\"/css/site.css\">'
routes = {
    'https://oldcafe.test/': f'<html><head><title>Old Cafe</title>{head}</head><body><h1>Old Cafe</h1>'
                             '<p>Old Cafe roasts coffee.</p><a href=\"/menu/\">Menu</a></body></html>',
    'https://oldcafe.test/menu/': f'<html><head><title>Menu | Old Cafe</title>{head}</head><body><h1>Menu</h1>'
                                  '<p>Espresso at Old Cafe.</p><a href=\"/\">Home</a></body></html>',
    'https://oldcafe.test/css/site.css': 'body{font-family:serif}',
}
def answer(request):
    url = str(request.url)
    if url not in routes:
        return httpx.Response(404, text='not found', headers={'content-type': 'text/html'})
    ctype = 'text/css' if url.endswith('.css') else 'text/html; charset=utf-8'
    return httpx.Response(200, content=routes[url].encode(), headers={'content-type': ctype})
http.TRANSPORT_OVERRIDE = httpx.MockTransport(answer)
source.public_host = lambda host: host == 'oldcafe.test'
fr = Registrar.objects.get(name='fr')
domain = Domain.objects.create(name='newcafe.test', registrar=fr, source=Domain.Source.OWNED)
site = Site.objects.create(domain=domain, kind=Site.Kind.MIGRATED, template=Template.objects.first(), locale='en')
job = services.start(site, User.objects.get(username='e2e'), source_url='https://oldcafe.test/')
assert job.status == 'built', (job.status, job.error)
"
nohup uv run python manage.py runserver 127.0.0.1:8000 --noreload >"$state/server.log" 2>&1 &
for _ in $(seq 60); do
	curl -sf -o /dev/null http://127.0.0.1:8000/login && echo "stand up" && exit 0
	sleep 1
done
cat "$state/server.log" >&2
exit 1
