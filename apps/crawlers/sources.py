"""Network sources: named groups of addresses, the operators' own or a crawler's published ones.

A source never answers anything on its own. Its effects: a controlled experiment answers its variants to
requests from its enabled sources (everyone else gets the site's ordinary policy), a network rule answers every
request from its group's enabled sources, and the simulator shows what a client there would be answered.
Networks are kept narrow, so neither can sweep in strangers.
"""

import csv
import io
import ipaddress
import re
from collections.abc import Iterable

from django.db import transaction

from .models import NetworkSource

MIN_PREFIX = {4: 16, 6: 32}  # a /8 or a whole provider would sweep in everyone else there
CSV_FIELDS = ["name", "group", "purpose", "cidr", "enabled", "notes"]
MAX_IMPORT_ROWS = 5000

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class InvalidSource(ValueError):
    pass


class ImportErrors(InvalidSource):
    """Every bad line of an import, so the whole file can be fixed in one go."""

    def __init__(self, errors: list[dict]):
        super().__init__(f"{len(errors)} line(s) with errors")
        self.errors = errors


def normalize(value: str) -> str:
    """'10.0.0.5' → '10.0.0.5/32', '2001:db8::/48' as is, '10.0.0.5/24' → '10.0.0.0/24'. Refuses what is not an
    address or network, and networks too wide to be one's own test clients."""
    text = (value or "").strip()
    if "%" in text:  # an IPv6 zone (fe80::1%eth0): Python matches it, Caddy's client_ip never does
        raise InvalidSource(f"“{text}” has an interface zone: give the address without “%…”")
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise InvalidSource(f"“{text}” is not an IPv4/IPv6 address or CIDR network") from exc
    if net.prefixlen < MIN_PREFIX[net.version]:
        raise InvalidSource(f"{net} is wider than /{MIN_PREFIX[net.version]}: list narrower networks, "
                            "not a whole provider")  # fmt: skip
    if net.is_unspecified or net.is_multicast:
        raise InvalidSource(f"{net} is not a client address")
    return str(net)


POOL_MAX = 1024  # networks one paste may add
SEPARATORS = re.compile(r"[\s,;]+")


def expand(text: str) -> tuple[list[str], list[str]]:
    """A pasted pool of addresses → (normalized networks, the parts that are not one). Separated by lines, commas,
    semicolons or spaces; "a-b" is a range of addresses, turned into the fewest networks that cover it exactly."""
    found, bad = [], []
    for part in SEPARATORS.split(text or ""):
        if not part:
            continue
        try:
            if "-" in part:
                first, last = (ipaddress.ip_address(x) for x in part.split("-", 1))
                if first.version != last.version or first > last:
                    raise InvalidSource(f"“{part}”: the range has to go from a lower to a higher address")
                nets = [normalize(str(n)) for n in ipaddress.summarize_address_range(first, last)]
            else:
                nets = [normalize(part)]
        except (InvalidSource, ValueError) as exc:
            bad.append(str(exc) if isinstance(exc, InvalidSource) else f"“{part}” is not an address, network or range")
            continue
        found += [n for n in nets if n not in found]
    if len(found) > POOL_MAX:
        bad.append(f"{len(found)} networks: at most {POOL_MAX} at once")
    return found, bad


def networks(cidrs: Iterable[str]) -> list[Network]:
    return [ipaddress.ip_network(c, strict=False) for c in cidrs]


def contains(cidrs: Iterable[str], ip: str | None) -> bool:
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr.version == net.version and addr in net for net in networks(cidrs))


def sample_ip(cidr: str) -> str:
    """An address inside the source, for the simulator: the address itself, or the network's first host."""
    net = ipaddress.ip_network(cidr, strict=False)
    if net.num_addresses == 1:
        return str(net.network_address)
    return str(next(net.hosts(), net.network_address))


def _bool(value: str) -> bool:
    v = (value or "").strip().lower()
    if v in ("", "1", "yes", "true", "on", "y"):
        return True
    if v in ("0", "no", "false", "off", "n"):
        return False
    raise InvalidSource(f"enabled: “{value}” is not yes/no")


def parse_csv(text: str) -> list[dict]:
    """Rows of a CSV with a header row; `cidr` required, the rest optional. Every error, with its line number,
    or the clean rows — never half of them."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or "cidr" not in [f.strip().lower() for f in reader.fieldnames]:
        raise InvalidSource("The first row must name the columns, including “cidr”")
    purposes = set(NetworkSource.Purpose.values)
    rows, errors, seen = [], [], {}
    for line, raw in enumerate(reader, start=2):
        if line - 1 > MAX_IMPORT_ROWS:
            raise InvalidSource(f"At most {MAX_IMPORT_ROWS} rows in one import")
        if None in raw:  # DictReader puts values beyond the header row under None
            errors.append({"line": line, "error": "More values than the first row has columns"})
            continue
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(r.values()):
            continue
        try:
            cidr = normalize(r.get("cidr", ""))
            purpose = r.get("purpose") or NetworkSource.Purpose.TEST_CLIENT
            if purpose not in purposes:
                raise InvalidSource(f"purpose: one of {', '.join(sorted(purposes))}")
            if cidr in seen:
                raise InvalidSource(f"{cidr} is also on line {seen[cidr]}")
            seen[cidr] = line
            rows.append({"cidr": cidr, "name": (r.get("name") or cidr)[:80], "group": r.get("group", "")[:80],
                         "purpose": purpose, "enabled": _bool(r.get("enabled", "")),
                         "notes": r.get("notes", "")})  # fmt: skip
        except InvalidSource as exc:
            errors.append({"line": line, "error": str(exc)})
    if errors:
        raise ImportErrors(errors)
    return rows


@transaction.atomic
def import_rows(rows: list[dict], actor=None) -> dict:
    """Create new sources, update the ones with the same network. Returns the counts."""
    existing = {s.cidr: s for s in NetworkSource.objects.filter(cidr__in=[r["cidr"] for r in rows])}
    created = updated = 0
    for r in rows:
        source = existing.get(r["cidr"])
        if source is None:
            NetworkSource.objects.create(**r, created_by=actor)
            created += 1
        elif any(getattr(source, k) != v for k, v in r.items()):
            for k, v in r.items():
                setattr(source, k, v)
            source.save()
            updated += 1
    return {"created": created, "updated": updated, "unchanged": len(rows) - created - updated}
