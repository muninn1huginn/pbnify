"""The shipped library: a plain page for every status templates exist for. None of them is a default: a status
answers with a page only after an admin chooses one, so no site's config changes by this migration. The content
is frozen here, not imported, so later changes to the code cannot change what this migration does."""

from django.db import migrations

CSS = 'body{margin:0;font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#1f2328;background:#f6f7f9;display:flex;min-height:100vh;align-items:center;justify-content:center}\nmain{max-width:32rem;padding:2rem;text-align:center}\nh1{font-size:3rem;margin:0;color:#57606a}\np{margin:.75rem 0 0}\n@media (prefers-color-scheme:dark){body{color:#e6edf3;background:#0d1117}h1{color:#8b949e}}'

TEMPLATES = {
    403: {
        "name": "Standard 403",
        "description": "Plain access denied page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>403 Access denied</title>\n</head>\n<body>\n<main>\n<h1>403</h1>\n<p>Access to this resource is not allowed for your client.</p>\n</main>\n</body>\n</html>',
    },
    404: {
        "name": "Standard 404",
        "description": "Plain not found page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>404 Not found</title>\n</head>\n<body>\n<main>\n<h1>404</h1>\n<p>The page you are looking for does not exist.</p>\n</main>\n</body>\n</html>',
    },
    410: {
        "name": "Standard 410",
        "description": "Plain gone page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>410 Gone</title>\n</head>\n<body>\n<main>\n<h1>410</h1>\n<p>This resource has been removed and will not come back.</p>\n</main>\n</body>\n</html>',
    },
    429: {
        "name": "Standard 429",
        "description": "Plain too many requests page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>429 Too many requests</title>\n</head>\n<body>\n<main>\n<h1>429</h1>\n<p>You are sending requests too quickly. Please slow down and try again later.</p>\n</main>\n</body>\n</html>',
    },
    500: {
        "name": "Standard 500",
        "description": "Plain server error page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>500 Server error</title>\n</head>\n<body>\n<main>\n<h1>500</h1>\n<p>Something went wrong on our side. Please try again later.</p>\n</main>\n</body>\n</html>',
    },
    503: {
        "name": "Standard 503",
        "description": "Plain temporarily unavailable page shipped with the platform",
        "html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<meta name="robots" content="noindex">\n<title>503 Temporarily unavailable</title>\n</head>\n<body>\n<main>\n<h1>503</h1>\n<p>The service is temporarily unavailable. Please try again later.</p>\n</main>\n</body>\n</html>',
    },
}


def seed(apps, schema_editor):
    Template = apps.get_model("crawlers", "ResponseTemplate")
    Version = apps.get_model("crawlers", "ResponseTemplateVersion")
    for status, t in TEMPLATES.items():
        if Template.objects.filter(name=t["name"]).exists():
            continue
        template = Template.objects.create(name=t["name"], status=status, description=t["description"], builtin=True)
        version = Version.objects.create(
            template=template, number=1, html=t["html"], css=CSS, headers={}, note="shipped with the platform"
        )
        template.current = version
        template.save(update_fields=["current"])


def unseed(apps, schema_editor):
    apps.get_model("crawlers", "ResponseTemplate").objects.filter(builtin=True, variants=None).delete()


class Migration(migrations.Migration):
    dependencies = [("crawlers", "0004_templates_and_sources")]

    operations = [migrations.RunPython(seed, unseed)]
