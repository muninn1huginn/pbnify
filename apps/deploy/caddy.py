def caddy_site_config(domain: str, root: str, *, behind_tunnel: bool = False) -> str:
    """Behind a Cloudflare Tunnel Caddy serves plain HTTP to cloudflared on the same host (HTTPS ends at
    Cloudflare); otherwise it gets certificates itself."""
    scheme = "http://" if behind_tunnel else ""
    return f"""# managed by pbonica — do not edit by hand
{scheme}{domain} {{
\troot * {root}/current
\tencode zstd gzip
\tfile_server
\theader {{
\t\tStrict-Transport-Security "max-age=31536000"
\t\tX-Content-Type-Options "nosniff"
\t\tReferrer-Policy "strict-origin-when-cross-origin"
\t\t-Server
\t}}
\thandle_errors {{
\t\trewrite * /404.html
\t\tfile_server
\t}}
}}

{scheme}www.{domain} {{
\tredir https://{domain}{{uri}} permanent
}}
"""
