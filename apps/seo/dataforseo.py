"""DataForSEO v3: Google organic SERP (with People also ask and Related searches), what Google has of a site
(site:), Google Ads search volume, the list of locations and the account balance. Basic auth with the API login
and API password.

Every call goes through apps.core.http (rate-limited family "dataforseo"; tests swap the transport).
"""

from decimal import Decimal

from django.core.cache import cache

from apps.core import http

from .models import DataForSeoAccount, SeoLocation

BASE = "https://api.dataforseo.com/v3"
OK = 20000


class SeoProviderError(Exception):
    """DataForSEO refused the call or answered with something unexpected. `transient`: its side failed (a 5xx, a
    timeout, "Internal SE Server Error"): the same call may well work a moment later."""

    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


def _server_side(code, message: str = "") -> bool:
    """DataForSEO's own failure: a 5xxxx status (40xxx are the request's), or a message that says it is internal
    ("Internal SE Server Error": Google's side, whatever code it comes with)."""
    return (isinstance(code, int) and 50000 <= code < 60000) or "internal" in (message or "").lower()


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
        raise SeoProviderError(f"Cannot reach DataForSEO: {exc}", transient=True) from exc
    if resp.status_code == 401:
        raise SeoProviderError("DataForSEO rejected the login or API password")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SeoProviderError(
            f"DataForSEO {path}: HTTP {resp.status_code}", transient=resp.status_code >= 500
        ) from exc
    if data.get("status_code") != OK:
        transient = _server_side(data.get("status_code"), data.get("status_message")) or resp.status_code >= 500
        raise SeoProviderError(f"DataForSEO: {data.get('status_message') or resp.status_code}", transient=transient)
    task = (data.get("tasks") or [{}])[0]
    if task.get("status_code") != OK:
        transient = _server_side(task.get("status_code"), task.get("status_message"))
        raise SeoProviderError(f"DataForSEO {path}: {task.get('status_message')}", transient=transient)
    return task.get("result") or [], Decimal(str(data.get("cost") or 0))


def balance() -> dict:
    result, _ = _call("GET", "/appendix/user_data")
    info = result[0] if result else {}
    return {"login": info.get("login"), "balance": (info.get("money") or {}).get("balance")}


# Languages Google is searched in (DataForSEO language_code → name): the common ones; any other code also works.
LANGUAGES = {
    "uk": "Ukrainian", "ru": "Russian", "en": "English", "pl": "Polish", "de": "German", "fr": "French",
    "es": "Spanish", "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "cs": "Czech", "sk": "Slovak",
    "ro": "Romanian", "hu": "Hungarian", "bg": "Bulgarian", "el": "Greek", "tr": "Turkish", "sv": "Swedish",
    "da": "Danish", "no": "Norwegian", "fi": "Finnish", "lt": "Lithuanian", "lv": "Latvian", "et": "Estonian",
    "hr": "Croatian", "sr": "Serbian", "sl": "Slovenian", "ka": "Georgian", "kk": "Kazakh", "az": "Azerbaijani",
    "he": "Hebrew", "ar": "Arabic", "hi": "Hindi", "ja": "Japanese", "ko": "Korean", "zh-CN": "Chinese",
}  # fmt: skip


def load_locations() -> int:
    """Google's locations (free call) into SeoLocation, once; the search reads the table."""
    if SeoLocation.objects.exists():
        return 0
    result, _ = _call("GET", "/serp/google/locations")
    rows = [
        SeoLocation(
            code=r["location_code"],
            name=r.get("location_name") or "",
            kind=r.get("location_type") or "",
            country=(r.get("country_iso_code") or "").upper()[:2],
            parent=r.get("location_code_parent"),
        )
        for r in result
        if r.get("location_code")
    ]
    SeoLocation.objects.bulk_create(rows, batch_size=5000, ignore_conflicts=True)
    return len(rows)


def countries() -> dict[str, int]:
    """ISO 3166 alpha-2 → Google location_code, for countries."""
    found = cache.get("dataforseo:countries")
    if found is None:
        load_locations()
        found = dict(SeoLocation.objects.filter(kind="Country").exclude(country="").values_list("country", "code"))
        cache.set("dataforseo:countries", found, 86400)
    return found


def search_locations(q: str, limit: int = 20) -> list[dict]:
    """Countries first, then regions and cities, whose name contains q."""
    load_locations()
    rows = SeoLocation.objects.filter(name__icontains=q.strip())[:500]
    order = {"Country": 0, "Region": 1, "State": 1, "City": 2}
    found = sorted(rows, key=lambda r: (order.get(r.kind, 3), len(r.name), r.name))[:limit]
    return [{"code": r.code, "name": r.name, "kind": r.kind, "country": r.country} for r in found]


def serp(
    keyword: str, location_code: int, language_code: str, depth: int = 10, device: str = "desktop", se_domain: str = ""
) -> dict:
    """Google's organic top `depth` for the keyword, plus People also ask and Related searches."""
    task = {
        "keyword": keyword,
        "location_code": location_code,
        "language_code": language_code,
        "device": device,
        "depth": depth,
        **({"se_domain": se_domain} if se_domain else {}),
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


def site_search(domain: str, depth: int = 100, location_code: int = 2840, language_code: str = "en") -> dict:
    """What Google has of a domain: the organic results of "site:<domain>" (up to `depth`) and Google's own count."""
    task = {"keyword": f"site:{domain}", "location_code": location_code, "language_code": language_code,
            "device": "desktop", "depth": depth}  # fmt: skip
    result, cost = _call("POST", "/serp/google/organic/live/regular", [task])
    page = result[0] if result else {}
    urls = [i["url"] for i in page.get("items") or [] if i.get("type") == "organic" and i.get("url")]
    return {"urls": urls, "total": page.get("se_results_count"), "cost": cost}


def search_volume(keywords: list[str], location_code: int, language_code: str) -> tuple[dict[str, int | None], Decimal]:
    """Monthly Google Ads search volume per keyword (up to 1000 per call)."""
    if not keywords:
        return {}, Decimal(0)
    task = {"keywords": keywords[:1000], "location_code": location_code, "language_code": language_code}
    result, cost = _call("POST", "/keywords_data/google_ads/search_volume/live", [task])
    return {r["keyword"]: r.get("search_volume") for r in result if r.get("keyword")}, cost
