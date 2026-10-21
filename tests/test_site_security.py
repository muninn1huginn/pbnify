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


def test_malware_signatures():
    from apps.wayback.malware import js_threat, script_threat

    assert js_threat("eval(unescape('%64%6f'))") == "obfuscated eval"
    assert js_threat("eval(function(p,a,c,k,e,d){return p})") == "packed eval (p,a,c,k,e)"
    assert js_threat("var m = new CoinHive.Anonymous('key'); m.start();") == "cryptominer"
    assert js_threat("document.write(unescape('" + "%3C%69" * 20 + "'))") == "encoded document.write"
    assert js_threat("document.write(unescape('%3C')+'!-'+'-')") is None  # opens a comment, not a payload
    assert js_threat("var x='" + "\\x41" * 100 + "';") == "long escaped payload"
    assert js_threat("function swap(img){ img.src = 'on.gif'; }") is None
    hosts = {"old.test", "www.old.test"}
    assert script_threat("window.location = 'http://pills.example/'", "http://old.test/", hosts) == (
        "redirect to http://pills.example/"
    )
    assert script_threat("location.href = '/contact.html'", "http://old.test/", hosts) is None
    assert script_threat("location.href = 'http://www.old.test/a.html'", "http://old.test/", hosts) is None
    assert script_threat("window.open('http://es.old.test/')", "http://old.test/", hosts) is None  # own subdomain
    share = "window.open('http://www.facebook.com/sharer.php?u=x','s','width=600')"
    assert script_threat(share, "http://old.test/", hosts, event="onclick") is None  # a share button
    assert script_threat(share, "http://old.test/", hosts) == "redirect to http://www.facebook.com/sharer.php?u=x"
    assert script_threat("top.location='http://evil.example/'", "http://old.test/", hosts, event="onclick")


def test_hacked_site_is_cleaned_and_menus_survive(tmp_path: Path):
    from apps.wayback.postprocess import process_site
    from apps.wayback.scope import Scope

    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    spam = "".join(f'<a href="http://casino{i}.example/">cheap pills {i}</a>' for i in range(5))
    menu = '<a href="a.html">A</a><a href="b.html">B</a><a href="c.html">C</a>'
    (raw / "index.html").write_text(
        "<html><head><title>Old</title><script>eval(unescape('%61'))</script>"
        "<script>function swap(i){i.src='on.gif'}</script></head>"
        f"<body onload=\"top.location='http://evil.example/'\">"
        f'<div style="display:none">{spam}</div><div id="menu" style="display:none">{menu}</div>'
        '<script src="miner.js"></script><p>Hello</p></body></html>'
    )
    for page in "abc":
        (raw / f"{page}.html").write_text(f"<html><body>{page}</body></html>")
    (raw / "miner.js").write_text("var miner = new CoinHive.Anonymous('k'); miner.start();")
    (raw / "dump.sql").write_text("INSERT INTO users ...")
    rels = ["index.html", "a.html", "b.html", "c.html", "miner.js", "dump.sql"]
    report = process_site(raw, out, Scope(host="old.test"), {r: f"http://old.test/{r}" for r in rels}, "old.test",
                          only=set(rels))  # fmt: skip

    html = (out / "index.html").read_text()
    assert "eval(" not in html and "evil.example" not in html and "casino" not in html
    assert "function swap" in html and 'id="menu"' in html  # the site's own code and hidden menu stay
    assert "malicious code" in (out / "miner.js").read_text() and not (out / "dump.sql").exists()
    assert sorted(report.malware_removed) == ["index.html: obfuscated eval", "index.html: redirect to "
                                              "http://evil.example/ in onload", "miner.js: cryptominer"]  # fmt: skip
    assert report.hidden_link_blocks_removed == ["index.html: 5 links"]
    assert report.sensitive_files_removed == ["dump.sql"]


def test_outdated_libraries():
    from apps.wayback.malware import outdated_library

    banner = "/*! jQuery v1.4.2 jquery.com */"
    assert outdated_library(banner, "js/lib.js") == "jQuery 1.4.2 (known XSS, fixed in 3.5.0)"
    assert outdated_library("(function(){})()", "js/jquery-1.7.1.min.js").startswith("jQuery 1.7.1")
    assert outdated_library("/*! jQuery v3.7.1 */", "js/jquery.js") is None
    assert outdated_library("/* Prototype JavaScript framework, version 1.6.0.3 */", "p.js").startswith("Prototype")
    assert outdated_library("function swap(){}", "js/menu.js") is None


def test_no_javascript_mode(tmp_path: Path):
    from apps.wayback.postprocess import process_site
    from apps.wayback.scope import Scope

    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "index.html").write_text(
        '<html><head><script src="menu.js"></script><script>var a=1;</script></head>'
        '<body onload="init()"><a href="javascript:openWin()">Open</a><a href="about.html" '
        'onmouseover="swap(this)">About</a><noscript><p>Plain menu</p></noscript></body></html>'
    )
    (raw / "about.html").write_text("<html><body>About</body></html>")
    (raw / "menu.js").write_text("function init(){}")
    rels = ["index.html", "about.html", "menu.js"]
    report = process_site(raw, out, Scope(host="old.test"), {r: f"http://old.test/{r}" for r in rels}, "old.test",
                          only=set(rels), strip_scripts=True)  # fmt: skip
    html = (out / "index.html").read_text()
    assert "<script" not in html and "onload" not in html and "onmouseover" not in html and "javascript:" not in html
    assert "Plain menu" in html and "<noscript" not in html and 'href="about.html"' in html
    assert not (out / "menu.js").exists() and report.script_files_removed == 1 and report.scripts_removed >= 5

    conf = caddy_site_config("old.test", "/srv/sites/old.test", legacy=True, scripts=False)
    assert "script-src 'none'" in conf
