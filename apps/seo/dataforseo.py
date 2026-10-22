"""DataForSEO v3: Google organic SERP (with People also ask and Related searches), Google Ads search volume,
the list of locations and the account balance. Basic auth with the API login and API password.

Every call goes through apps.core.http (rate-limited family "dataforseo"; tests swap the transport).
"""

from decimal import Decimal

from django.core.cache import cache

from apps.core import http

from .models import DataForSeoAccount

BASE = "https://api.dataforseo.com/v3"
OK = 20000


class SeoProviderError(Exception):
    """DataForSEO refused the call or answered with something unexpected."""


def _auth() -> tuple[str, str]:
    account = DataForSeoAccount.current()
    if not account.has_key:
        raise SeoProviderError("No DataForSEO account: an admin adds it in Settings → DataForSEO")
    if not account.is_active:
        raise SeoProviderError("DataForSEO is switched off in Settings")
    return account.credentials["login"], account.credentials["password"]


def _call(method: str, path: str, payload=None) -> tuple[list, Decimal]:
    """→ (the first task's result list, cost in USD). Raises SeoProviderError on any refusal."""
    try:
        resp = http.request("dataforseo", method, f"{BASE}{path}", auth=_auth(), json=payload, timeout=90)
    except http.httpx.HTTPError as exc:
        raise SeoProviderError(f"Cannot reach DataForSEO: {exc}") from exc
    if resp.status_code == 401:
        raise SeoProviderError("DataForSEO rejected the login or API password")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SeoProviderError(f"DataForSEO {path}: HTTP {resp.status_code}") from exc
    if data.get("status_code") != OK:
        raise SeoProviderError(f"DataForSEO: {data.get('status_message') or resp.status_code}")
    task = (data.get("tasks") or [{}])[0]
    if task.get("status_code") != OK:
        raise SeoProviderError(f"DataForSEO {path}: {task.get('status_message')}")
    return task.get("result") or [], Decimal(str(data.get("cost") or 0))


def balance() -> dict:
    result, _ = _call("GET", "/appendix/user_data")
    info = result[0] if result else {}
    return {"login": info.get("login"), "balance": (info.get("money") or {}).get("balance")}


def countries() -> dict[str, int]:
    """ISO 3166 alpha-2 → Google location_code, for countries (the list is free; cached for a day)."""
    found = cache.get("dataforseo:countries")
    if found is None:
        result, _ = _call("GET", "/serp/google/locations")
        found = {
            r["country_iso_code"].upper(): r["location_code"]
            for r in result
            if r.get("location_type") == "Country" and r.get("country_iso_code")
        }
        cache.set("dataforseo:countries", found, 86400)
    return found


def serp(keyword: str, location_code: int, language_code: str, depth: int = 10) -> dict:
    """Google's organic top `depth` for the keyword, plus People also ask and Related searches."""
    task = {
        "keyword": keyword,
        "location_code": location_code,
        "language_code": language_code,
        "device": "desktop",
        "depth": depth,
    }
    result, cost = _call("POST", "/serp/google/organic/live/advanced", [task])
    items = (result[0] if result else {}).get("items") or []
    organic, questions, related = [], [], []
    for item in items:
        kind = item.get("type")
        if kind == "organic" and item.get("url"):
            organic.append(
                {
                    "position": item.get("rank_group"),
                    "url": item["url"],
                    "domain": item.get("domain") or "",
                    "title": item.get("title") or "",
                    "description": item.get("description") or "",
                }
            )
        elif kind == "people_also_ask":
            questions += [q.get("title") for q in item.get("items") or [] if q.get("title")]
        elif kind == "related_searches":
            related += [r for r in item.get("items") or [] if isinstance(r, str)]
    return {"organic": organic[:depth], "questions": questions, "related": related, "cost": cost}


def search_volume(keywords: list[str], location_code: int, language_code: str) -> tuple[dict[str, int | None], Decimal]:
    """Monthly Google Ads search volume per keyword (up to 1000 per call)."""
    if not keywords:
        return {}, Decimal(0)
    task = {"keywords": keywords[:1000], "location_code": location_code, "language_code": language_code}
    result, cost = _call("POST", "/keywords_data/google_ads/search_volume/live", [task])
    return {r["keyword"]: r.get("search_volume") for r in result if r.get("keyword")}, cost
