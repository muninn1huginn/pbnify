"""The renderer's only way out (docs/MIGRATION.md, section 7): an HTTP proxy that connects to public addresses only.

The renderer sits on a network with no route anywhere but here. Every connection is checked: the name is resolved
here, every address it has must be a public one, and the proxy connects to the address it checked (a name that
resolves elsewhere afterwards changes nothing). Private, loopback, link-local and the platform's own networks are
refused, so a page the browser renders cannot reach the platform, the host or the LAN. Plain HTTP (an absolute URI)
and CONNECT (HTTPS, WebSockets) on the usual web ports; a tunnel lives at most TUNNEL_SECONDS.

Standard library only: it runs in its own small container, with no secrets and no volumes.
"""

import asyncio
import ipaddress
import os
import socket
import sys
from urllib.parse import urlsplit

PORTS = {80, 443, 8080, 8443}
TUNNEL_SECONDS = int(os.environ.get("TUNNEL_SECONDS", "90"))
MAX_HEADER = 16384


def allowed(host: str, port: int) -> str | None:
    """The address to connect to, or None: the port a web one and every address of the name public."""
    if port not in PORTS or not host or len(host) > 253:
        return None
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, ValueError):
        return None
    addresses = [i[4][0] for i in infos]
    if not addresses or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        return None
    return addresses[0]


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


def target_of(method: str, target: str) -> tuple[str, int, str]:
    """(host, port, the request target to send on) of a proxy request line."""
    if method == "CONNECT":
        host, _, port = target.rpartition(":")
        return host.strip("[]"), int(port), ""
    parts = urlsplit(target)
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError("an absolute http:// URI")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return parts.hostname, parts.port or 80, path


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
    except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        writer.close()
        return
    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, version = lines[0].split(" ", 2)
        host, port, path = target_of(method, target)
    except ValueError:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
        writer.close()
        return
    address = allowed(host, port)
    if address is None:
        print(f"refused {method} {host}:{port}", file=sys.stderr, flush=True)
        writer.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\nnot a public address\n")
        writer.close()
        return
    try:
        up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
    except (TimeoutError, OSError):
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
        writer.close()
        return
    if method == "CONNECT":
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    else:  # the request as it came, its target made origin-form, proxy headers dropped
        headers = [h for h in lines[1:] if h and not h.lower().startswith(("proxy-", "connection:"))]
        up_writer.write(f"{method} {path} {version}\r\n".encode("latin-1"))
        up_writer.write(("\r\n".join([*headers, "Connection: close"]) + "\r\n\r\n").encode("latin-1"))
    await writer.drain()
    try:
        await asyncio.wait_for(asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer)), TUNNEL_SECONDS)
    except TimeoutError:
        up_writer.close()
        writer.close()


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", int(os.environ.get("PORT", "3128")), limit=MAX_HEADER)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
