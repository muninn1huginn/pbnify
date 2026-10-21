"""Per-site look: sites built by the platform should not share markup, paths, service files or headers."""

import re

import pytest

from apps.builder.look import Look
from apps.builder.static_builder import MANIFEST, build_site
from apps.deploy.caddy import CSP_STRICT, caddy_site_config, security_headers
from apps.wayback.postprocess import write_meta_files

pytestmark = pytest.mark.django_db


def _files(result):
    return {rel: (result.path / rel).read_text() for rel in result.files}


def test_same_seed_same_site_new_seed_new_site(make_site):
    site = make_site(contacts={"Email": "hello@example.com"})
    first, again = _files(build_site(site)), _files(build_site(site))
    assert first == again, "a rebuild must not change the look"

    site.look_seed = "another-seed"
    site.save()
    other = _files(build_site(site))
    assert other != first


def test_sites_do_not_share_paths_classes_or_service_files(make_site):
    looks, builds = [], []
    for i in range(12):
        site = make_site(name=f"s{i}.test", contacts={"Email": "a@b.test"})
        builds.append(build_site(site))
        looks.append(Look.for_site(site))
    for result in builds:
        assert result.problems == [], result.problems
        assert not (result.path / "manifest.json").exists() and (result.path / MANIFEST).is_file()
    assert len({lk.css_path for lk in looks}) > 2
    assert len({tuple(lk.cls.values()) for lk in looks}) == 12
    assert len({(r.path / "robots.txt").read_text().replace(r.path.parent.name, "") for r in builds}) > 3
    assert len({lk.colors for lk in looks}) == 12
    for lk in looks:
        assert len(set(lk.cls.values())) == len(lk.cls), "one class name per role"


def test_every_look_builds_a_valid_site(make_site):
    site = make_site(contacts={"Email": "a@b.test"})
    for seed in (f"seed-{i}" for i in range(40)):
        site.look_seed = seed
        site.save()
        result = build_site(site)
        look = Look.from_seed(seed)
        assert result.problems == [], (seed, result.problems)
        index = (result.path / "index.html").read_text()
        assert f'href="{look.css_href()}"' in index and f'href="/{look.favicon_path}"' in index
        robots = (result.path / "robots.txt").read_text()
        assert f"Sitemap: https://glow.test/{look.sitemap_path}" in robots
        assert re.search(r"^(Allow: /|Disallow:)$", robots, re.M), robots
        assert "Disallow: /\n" not in robots, "the site must stay crawlable"


def test_brand_colours_and_fonts_win_over_the_look(make_site):
    site = make_site(primary_color="#112233", font_heading="Lora")
    css = (build_site(site).path / Look.for_site(site).css_path).read_text()
    assert "#112233" in css and '"Lora",' in css
    default = make_site(name="d.test")
    look = Look.for_site(default)
    css = (build_site(default).path / look.css_path).read_text()
    assert look.colors[0] in css and "#7a4b5c" not in css and "Playfair" not in css


def test_headers_keep_the_same_protection_in_another_order():
    plain = caddy_site_config("glow.test", "/srv/sites/glow.test")
    seen = set()
    for i in range(10):
        look = Look.from_seed(f"h{i}")
        conf = caddy_site_config("glow.test", "/srv/sites/glow.test", look=look)
        csp = re.search(r'Content-Security-Policy "([^"]+)"', conf).group(1)
        assert sorted(csp.split("; ")) == sorted(CSP_STRICT.split("; "))
        names = [h.split(" ")[0] for h in security_headers(CSP_STRICT, look)]
        assert sorted(names) == sorted(h.split(" ")[0] for h in security_headers(CSP_STRICT))
        assert all(f in conf for f in ("camera=()", "microphone=()", "geolocation=()"))
        seen.add(conf)
    assert len(seen) == 10 and plain not in seen


def test_restored_site_takes_a_new_look_at_build(tmp_path):
    (tmp_path / "index.html").write_text("<html><body>home</body></html>")
    old, new = Look.from_seed("a"), Look.from_seed("b")
    while new.sitemap_path == old.sitemap_path:  # find a seed whose sitemap lives elsewhere
        new = Look.from_seed(new.seed + "x")
    write_meta_files(tmp_path, "old.test", old)
    write_meta_files(tmp_path, "old.test", new)
    assert not (tmp_path / old.sitemap_path).exists(), "the previous generated sitemap is replaced"
    assert "https://old.test/" in (tmp_path / new.sitemap_path).read_text()
    assert new.sitemap_path in (tmp_path / "robots.txt").read_text()
