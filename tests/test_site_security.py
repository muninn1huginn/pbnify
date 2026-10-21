"""What visitors of a published site are protected from: headers, files that never go live, cleanup."""

import re
from pathlib import Path

from apps.deploy.caddy import BLOCKED_FILES, CSP_LEGACY, CSP_STRICT, caddy_site_config
from apps.wayback.postprocess import Report, remove_sensitive_files


def test_caddy_config_locks_sites_to_their_own_files():
    strict = caddy_site_config("glow.test", "/srv/sites/glow.test")
    legacy = caddy_site_config("old.test", "/srv/sites/old.test", legacy=True)
    assert CSP_STRICT in strict and "'unsafe-inline'" not in strict
    assert CSP_LEGACY in legacy  # old pages need inline rollovers and styles, but still nothing external
    for conf in (strict, legacy):
        assert "default-src 'self'" in conf and "form-action 'none'" in conf and "object-src 'none'" in conf
        assert conf.count("Content-Security-Policy") == 2  # error pages carry the headers too
        assert "error @hidden 404" in conf and "not path /.well-known/*" in conf  # ACME still works


def test_blocked_file_pattern():
    blocked = re.compile(BLOCKED_FILES)
    for path in ["/dump.sql", "/wp-config.php.bak", "/.env", "/site.tar.gz", "/index.html~", "/x/DB.SQLITE"]:
        assert blocked.search(path), path
    for path in ["/index.html", "/page.php/index.html", "/css/site.css", "/logo.gif", "/docs/guide.pdf"]:
        assert not blocked.search(path), path


def test_sensitive_files_never_reach_the_release(tmp_path: Path):
    for rel in ["index.html", "backup/db.sql", ".git/config", "wp-config.php.bak", "img/.DS_Store", "logo.gif"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    report = Report()
    remove_sensitive_files(tmp_path, report)
    assert sorted(report.sensitive_files_removed) == [".git/config", "backup/db.sql", "img/.DS_Store",
                                                      "wp-config.php.bak"]  # fmt: skip
    assert (tmp_path / "index.html").exists() and (tmp_path / "logo.gif").exists()
