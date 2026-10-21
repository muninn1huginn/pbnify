"""Regressions found by the Crawler Access functional acceptance run (CRAWLER_ACCEPTANCE_REPORT.md)."""

import subprocess

import pytest

from apps.core.models import AuditLog
from apps.crawlers.models import Action, CrawlerRule, Experiment
from apps.crawlers.policy import InvalidRule, validate_rule
from apps.crawlers.sources import InvalidSource, normalize

from .test_crawlers import CADDY, admin_client, needs_caddy

pytestmark = pytest.mark.django_db

# Accepted by Python's re, refused by Caddy's RE2 when the config loads (every apply would fail validate), or
# read otherwise by Caddy than by the simulator.
NOT_RE2 = [r"a{1001}bot", r"x{2,1001}bot", r"(a{100}){100}bot", r"((a{30}){30}){30}bot", r"foo\Zbot", r"(?x)foo bot",
           r"(?#c)foobot", r"(?a)foobot", r"(?u)foobot", r"foo\N{LATIN SMALL LETTER A}bot", r"foo\U00000041bot",
           "foo" + chr(92) + "u0041bot", r"[[:alpha:]]+bot", r"foo{$HOME}bot"]  # fmt: skip
RE2_OK = [r"(?P<n>foo)bot", r"(?s:foo.)bot", r"(?-i:Foo)bot", r"\bfoobot", r"foo\\Zbot", r"a{1000}bot",
          r"(a{10}){100}bot", r"(?i)foobot", r"foo\$bot", r"foo\x41bot", r"(ab){2}x"]  # fmt: skip


def test_a_source_with_an_interface_zone_is_refused():
    """D1: fe80::1%eth0 was stored as a source; Python then counted fe80::1 as inside it, Caddy's client_ip never."""
    for value in ("fe80::1%eth0", "fe80::1%eth0/128", "2001:db8::1%1"):
        with pytest.raises(InvalidSource, match="zone"):
            normalize(value)
    r = admin_client().post("/api/crawler/sources/", {"name": "z", "cidr": "fe80::1%eth0"}, format="json")
    assert r.status_code == 400 and "zone" in str(r.json())


@pytest.mark.parametrize("pattern", NOT_RE2)
def test_regex_rules_caddy_cannot_load_are_refused(pattern):
    """D2: such a rule saved fine and then made every apply of every site fail `caddy validate`."""
    with pytest.raises(InvalidRule):
        validate_rule(pattern=pattern, match="regex", category="custom", action=Action.FORBID)


@pytest.mark.parametrize("pattern", RE2_OK)
def test_regex_rules_re2_accepts_stay_allowed(pattern):
    validate_rule(pattern=pattern, match="regex", category="custom", action=Action.FORBID)


@needs_caddy
def test_every_regex_the_validator_accepts_loads_in_caddy(tmp_path):
    """The allowed side, checked by the real binary through an import (as on a node)."""
    from apps.crawlers.policy import combined, rule_regex

    for pattern in RE2_OK:
        snippet = tmp_path / "s.caddy"
        snippet.write_text(f"http://x {{\n\t@m header_regexp User-Agent `{combined([rule_regex(pattern, 'regex')])}`\n"
                           "\trespond @m 403\n}\n")  # fmt: skip
        main = tmp_path / "Caddyfile"
        main.write_text(f"{{\n\tadmin off\n}}\nimport {snippet}\n")
        p = subprocess.run([CADDY, "validate", "--config", str(main), "--adapter", "caddyfile"], capture_output=True,
                           text=True)  # fmt: skip
        assert p.returncode == 0, (pattern, p.stderr[-300:])


def test_editing_a_draft_experiment_is_in_the_change_log(make_site):
    """D3: create, start and stop were logged; changing a draft (environment, sources, variants) was not."""
    c = admin_client()
    sites = [make_site(f"cl{i}.test") for i in range(2)]
    exp = c.post("/api/crawler/experiments/", {
        "name": "draft", "rules": [CrawlerRule.objects.get(name="AhrefsBot").pk], "sites": [s.pk for s in sites],
        "variants": [{"key": "A", "action": "log"}, {"key": "B", "action": "forbid"}],
    }, format="json").json()  # fmt: skip
    r = c.patch(f"/api/crawler/experiments/{exp['id']}/", {"name": "draft 2", "environment": "sandbox"}, format="json")
    assert r.status_code == 200
    entry = AuditLog.objects.filter(details__action="crawler_experiment_updated").get()
    assert entry.details["environment"] == Experiment.Environment.SANDBOX
    assert entry.details["fields"] == ["environment", "name"]
    changes = [x["action"] for x in c.get("/api/crawler/changes/").json()]
    assert "crawler_experiment_updated" in changes
