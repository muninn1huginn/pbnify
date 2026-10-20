def caddy_site_config(domain: str, root: str) -> str:
    return f"""# managed by beautynet — do not edit by hand
{domain} {{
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

www.{domain} {{
\tredir https://{domain}{{uri}} permanent
}}
"""
