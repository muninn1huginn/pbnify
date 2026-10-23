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


def test_headers_vary_by_site_but_never_below_the_protection():
    """One fixed set of headers on every site is a fingerprint of the network: each site sends its own subset, in
    its own order, while every site keeps its own-files-only CSP, its script policy, framing stopped and HSTS."""
    from collections import Counter

    plain = caddy_site_config("glow.test", "/srv/sites/glow.test")
    sets = Counter()
    for i in range(300):
        look = Look.from_seed(f"h{i}")
        for kind, script in (("strict", "script-src 'self'"), ("legacy", "script-src 'self' 'unsafe-inline'"),
                             ("no_scripts", "script-src 'none'")):  # fmt: skip
            headers = security_headers(kind, look)
            assert headers == security_headers(kind, Look.from_seed(f"h{i}")), "the same site, the same headers"
            named = {h.split(" ")[0]: h for h in headers}
            policy = re.search(r'Content-Security-Policy "([^"]+)"', named["Content-Security-Policy"]).group(1)
            directives = dict((d.split(" ", 1) + [""])[:2] for d in policy.split("; "))
            assert directives["default-src"] == "'self'" and script in policy, (kind, policy)
            assert directives["img-src"] == "'self' data:" and directives["font-src"] == "'self' data:"
            assert "Strict-Transport-Security" in named and "-Server" in named
            frame = named.get("X-Frame-Options", "")
            assert "frame-ancestors" in directives or frame, "framing is always stopped"
            if "frame-ancestors" in directives and frame:
                expected = {"'self'": "SAMEORIGIN", "'none'": "DENY"}[directives["frame-ancestors"]]
                assert expected in frame, "the two never disagree"
        sets[(tuple(sorted(named)), tuple(sorted(directives)))] += 1
        conf = caddy_site_config("glow.test", "/srv/sites/glow.test", look=look)
        assert conf.count("Content-Security-Policy") == 2 and conf != plain
    assert len(sets) > 100, f"only {len(sets)} different sets of headers over 300 sites"
    assert sets.most_common(1)[0][1] <= 6, "no set of headers is shared by many sites"
    full = (tuple(sorted(h.split(" ")[0] for h in security_headers("strict"))),
            tuple(sorted(d.split(" ")[0] for d in CSP_STRICT.split("; "))))  # fmt: skip
    assert sets[full] <= 3, "the old fixed set is not what sites send any more"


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


def test_robots_comments_differ_between_sites_and_approved_ai_builds_keep_theirs():
    looks = [Look.from_seed(f"seed-{i}") for i in range(400)]
    commented = [lk for lk in looks if lk.robots["comment"]]
    firsts = {lk.robots_txt(f"https://s{i}.test").splitlines()[0].replace(f"s{i}.test", "HOST") for i, lk in
              enumerate(commented)}  # fmt: skip
    assert len(firsts) >= 5, firsts
    lk = commented[0]
    assert lk.robots_txt("https://a.test") == lk.robots_txt("https://a.test"), "the same site, the same file"
    assert lk.robots_txt("https://a.test", varied_comment=False).startswith("# robots.txt for a.test\n")
