"""Per-site Caddy config. Sites are static files; the headers make the browser enforce that they stay so.

The Content-Security-Policy allows the site's own files only: nothing is loaded from or sent to another
host, forms post nowhere, plugins are off and other sites cannot frame it. So even a script the cleanup
missed cannot pull in code or leak anything. Restored ("legacy") sites keep inline scripts and styles,
which old pages need for rollovers and layout; generated sites get no inline code at all.
"""

CSP_COMMON = (
    "default-src 'self'; img-src 'self' data:; font-src 'self' data:; media-src 'self'; connect-src 'self'; "
    "object-src 'none'; frame-src 'self'; frame-ancestors 'self'; base-uri 'self'; form-action 'none'; "
    "upgrade-insecure-requests"
)
CSP_STRICT = f"{CSP_COMMON}; script-src 'self'; style-src 'self'"
CSP_LEGACY = f"{CSP_COMMON}; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'"
CSP_NO_SCRIPTS = f"{CSP_COMMON}; script-src 'none'; style-src 'self' 'unsafe-inline'"  # restored, JS stripped

# Never served even if such a file ends up in a release: dumps, backups, configs, keys, archives.
BLOCKED_FILES = (
    r"(?i)(\.(sql|bak|old|orig|save|swp|tmp|env|log|ini|conf|cfg|config|inc|key|pem|crt|p12|pfx|htpasswd|"
    r"htaccess|db|sqlite|sqlite3|mdb|tar|tgz|gz|bz2|xz|zip|rar|7z)|~)$"
)


def security_headers(csp: str, look=None) -> list[str]:
    """The same protection on every site; with a look, values that are equally safe and the order differ."""
    h = look.headers if look else {}
    permissions = h.get("permissions") or ["camera=()", "microphone=()", "geolocation=()", "payment=()", "usb=()",
                                           "interest-cohort=()"]  # fmt: skip
    headers = [
        f'Strict-Transport-Security "{h.get("hsts", "max-age=31536000")}"',
        f'Content-Security-Policy "{look.order_csp(csp) if look else csp}"',
        f'X-Frame-Options "{h.get("frame", "SAMEORIGIN")}"',
        'X-Content-Type-Options "nosniff"',
        f'Referrer-Policy "{h.get("referrer", "strict-origin-when-cross-origin")}"',
        f'Permissions-Policy "{", ".join(permissions)}"',
        'Cross-Origin-Opener-Policy "same-origin"',
        "-Server",
    ]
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
) -> str:
    """Behind a Cloudflare Tunnel Caddy serves plain HTTP to cloudflared on the same host (HTTPS ends at
    Cloudflare); otherwise it gets certificates itself. `access` is the site's crawler policy
    (apps.crawlers.policy.AccessPolicy): its answers (403, 410, 429…) come before the files, and with any rule or
    experiment on the site its requests go to `access_log` as JSON for the metrics."""
    from apps.crawlers.policy import access_log_block

    scheme = "http://" if behind_tunnel else ""
    # A response template sets its own CSP (its inline CSS must render). The site's header block is applied
    # after it (deferred), so there the site's CSP becomes a default ("?") that keeps the template's.
    keep_page_csp = access is not None and access.uses_templates

    def header_block(indent: str, soft_csp: bool = False) -> str:
        csp = (CSP_LEGACY if scripts else CSP_NO_SCRIPTS) if legacy else CSP_STRICT
        headers = security_headers(csp, look)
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
        "\tfile_server\n"
        f"{header_block(chr(9), keep_page_csp)}"
        f"{access_log_block(access_log) if access is not None and access.logging and access_log else ''}"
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
