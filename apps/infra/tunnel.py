"""Cloudflare Tunnel ingress for servers without a public IP of their own (e.g. behind NAT in a DMZ).

One remotely-managed tunnel per server. Its public hostnames are exactly the domains of the sites on
the server, kept in sync whenever a site lands on, moves off or is deleted from it.
"""

TUNNEL_PREFIX = "pbnify-"  # tunnels made before the rename are called pbonica-<server>; they are renamed in place
ORIGIN = "http://localhost:80"  # Caddy on the server; TLS ends at Cloudflare, the tunnel itself is encrypted


def hostnames(server) -> list[str]:
    names = server.sites.exclude(status="archived").values_list("domain__name", flat=True)
    return sorted(h for name in names for h in (name, f"www.{name}"))


def ensure_tunnel(server) -> str:
    """Create the server's tunnel if needed; returns the token cloudflared runs with (never stored)."""
    tunnel = server.tunnel_provider.adapter().ensure_tunnel(f"{TUNNEL_PREFIX}{server.name}", server.tunnel_id)
    if server.tunnel_id != tunnel["id"]:
        server.tunnel_id = tunnel["id"]
        server.save(update_fields=["tunnel_id", "updated_at"])
    return tunnel["token"]


def sync_ingress(server) -> list[str]:
    names = hostnames(server)
    server.tunnel_provider.adapter().set_tunnel_ingress(server.tunnel_id, names, ORIGIN)
    return names


def cname_target(server) -> str:
    return f"{server.tunnel_id}.cfargotunnel.com"
