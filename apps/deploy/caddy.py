"""Per-site Caddy config. Sites are static files; the headers make the browser enforce that they stay so.

The Content-Security-Policy allows the site's own files only: nothing is loaded from or sent to another
host, forms post nowhere, plugins are off and other sites cannot frame it. So even a script the cleanup
missed cannot pull in code or leak anything. Restored ("legacy") sites keep inline scripts and styles,
which old pages need for rollovers and layout; generated sites get no inline code at all.
"""

# What a site's scripts and styles may be, by kind of site: generated ones have no inline code at all; restored
# ("legacy") pages keep inline scripts and styles for their rollovers and layout, or lose every script.
SCRIPTS = {
    "strict": ("'self'", "'self'"),
    "legacy": ("'self' 'unsafe-inline'", "'self' 'unsafe-inline'"),
    "no_scripts": ("'none'", "'self' 'unsafe-inline'"),
}
# Every site's CSP says these, whatever its look: the protection itself (own files only, the script policy).
REQUIRED = ("default-src", "img-src", "font-src", "script-src", "style-src")
# The rest of the full policy, as the neutral look sends it; a site's look keeps a subset (Look.header_profile).
OPTIONAL = {"media-src": "'self'", "connect-src": "'self'", "object-src": "'none'", "frame-src": "'self'",
            "frame-ancestors": "'self'", "base-uri": "'self'", "form-action": "'none'",
            "upgrade-insecure-requests": ""}  # fmt: skip

ORDER = ("default-src", "img-src", "font-src", "media-src", "connect-src", "object-src", "frame-src", "frame-ancestors",
         "base-uri", "form-action", "upgrade-insecure-requests", "script-src", "style-src")  # fmt: skip


def csp(kind: str, optional: dict | None = None) -> str:
    """The Content-Security-Policy of a kind of site; `optional` (a look's choice) replaces the optional part."""
    script, style = SCRIPTS[kind]
    parts = {"default-src": "'self'", "img-src": "'self' data:", "font-src": "'self' data:"}
    parts.update(OPTIONAL if optional is None else optional)
    parts.update({"script-src": script, "style-src": style})
    return "; ".join(f"{k} {parts[k]}".strip() for k in ORDER if k in parts)


CSP_STRICT, CSP_LEGACY, CSP_NO_SCRIPTS = csp("strict"), csp("legacy"), csp("no_scripts")

# Never served even if such a file ends up in a release: dumps, backups, configs, keys, archives.
BLOCKED_FILES = (
    r"(?i)(\.(sql|bak|old|orig|save|swp|tmp|env|log|ini|conf|cfg|config|inc|key|pem|crt|p12|pfx|htpasswd|"
    r"htaccess|db|sqlite|sqlite3|mdb|tar|tgz|gz|bz2|xz|zip|rar|7z)|~)$"
)


def security_headers(kind: str, look=None) -> list[str]:
    """A site's security headers. Without a look (or the neutral one): the full set. With a site's look: the
    protection every site keeps — HSTS, a CSP that allows its own files only with its script policy, and framing
    stopped by frame-ancestors or X-Frame-Options (consistent when both are sent) — and, from its header profile,
    which optional headers and directives it sends, with values and order of its own."""
    h = look.headers if look else {}
    profile = look.header_profile if look else None
    permissions = h.get("permissions") or ["camera=()", "microphone=()", "geolocation=()", "payment=()", "usb=()",
                                           "interest-cohort=()"]  # fmt: skip
    policy = csp(kind, profile["csp"] if profile else None)
    if look:
        policy = look.order_csp(policy)
    headers = [
        f'Strict-Transport-Security "{h.get("hsts", "max-age=31536000")}"',
        f'Content-Security-Policy "{policy}"',
    ]
    if profile is None:
        headers += [
            f'X-Frame-Options "{h.get("frame", "SAMEORIGIN")}"',
            'X-Content-Type-Options "nosniff"',
            f'Referrer-Policy "{h.get("referrer", "strict-origin-when-cross-origin")}"',
            f'Permissions-Policy "{", ".join(permissions)}"',
            'Cross-Origin-Opener-Policy "same-origin"',
        ]
    else:
        optional = [
            (profile["x_frame"], f'X-Frame-Options "{profile["x_frame"]}"'),
            (profile["nosniff"], 'X-Content-Type-Options "nosniff"'),
            (profile["referrer"], f'Referrer-Policy "{h.get("referrer", "strict-origin-when-cross-origin")}"'),
            (profile["permissions"], f'Permissions-Policy "{", ".join(permissions)}"'),
            (profile["coop"], 'Cross-Origin-Opener-Policy "same-origin"'),
            (profile["corp"], f'Cross-Origin-Resource-Policy "{profile["corp"]}"'),
            (profile["x_xss"], 'X-XSS-Protection "0"'),
            (profile["x_permitted"], 'X-Permitted-Cross-Domain-Policies "none"'),
        ]
        headers += [header for wanted, header in optional if wanted]
    headers.append("-Server")
    return look.order_headers(headers) if look else headers


def caddy_site_config(
    domain: str,
    root: str,
    *,
    behind_tunnel: bool = False,
    legacy: bool = False,
    scripts: bool = True,
    look=None,
    access=None,
    access_log: str = "",
    redirects: str = "",
    hreflang: str = "",
) -> str:
    """Behind a Cloudflare Tunnel Caddy serves plain HTTP to cloudflared on the same host (HTTPS ends at
    Cloudflare); otherwise it gets certificates itself. `access` is the site's crawler policy
    (apps.crawlers.policy.AccessPolicy): its answers (403, 410, 429…) come before the files. Every request goes to
    `access_log` as JSON: Crawler Access measures from it, Traffic counts from it (docs/TRAFFIC.md). `redirects`
    are the site's redirect lines (apps.redirects.render): a route of its own, before the files. `hreflang`: its
    Link header lines (apps.sites.hreflang.caddy_lines), on pages that exist only."""
    from apps.crawlers.policy import access_log_block

    scheme = "http://" if behind_tunnel else ""
    # A response template sets its own CSP (its inline CSS must render). The site's header block is applied
    # after it (deferred), so there the site's CSP becomes a default ("?") that keeps the template's.
    keep_page_csp = access is not None and access.uses_templates

    def header_block(indent: str, soft_csp: bool = False) -> str:
        kind = ("legacy" if scripts else "no_scripts") if legacy else "strict"
        headers = security_headers(kind, look)
        if soft_csp:
            headers = [f"?{h}" if h.startswith("Content-Security-Policy ") else h for h in headers]
        lines = "".join(f"{indent}\t{h}\n" for h in headers)
        return f"{indent}header {{\n{lines}{indent}}}\n"

    return (
        "# managed by PBNify — do not edit by hand\n"
        f"{scheme}{domain} {{\n"
        f"\troot * {root}/current\n"
        "\tencode zstd gzip\n"
        "\t@hidden {\n\t\tpath */.*\n\t\tnot path /.well-known/*\n\t}\n"
        f"\t@blocked path_regexp blocked {BLOCKED_FILES}\n"
        "\terror @hidden 404\n"
        "\terror @blocked 404\n"
        f"{access.render() if access else ''}"
        f"{redirects}"
        f"{hreflang}"
        "\tfile_server\n"
        f"{header_block(chr(9), keep_page_csp)}"
        f"{access_log_block(access_log) if access_log else ''}"
        "\thandle_errors {\n"
        f"{header_block(chr(9) * 2)}"
        "\t\trewrite * /404.html\n"
        "\t\tfile_server\n"
        "\t}\n"
        "}\n\n"
        f"{scheme}www.{domain} {{\n"
        f"\tredir https://{domain}{{uri}} permanent\n"
        "}\n"
    )
