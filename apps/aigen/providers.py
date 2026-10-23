"""Text-generation providers. The pipeline talks to `Provider`; nothing else knows which one is behind it.

ClaudeProvider - the Anthropic SDK with the platform's key (Settings → Claude API). Structured JSON output,
the stable system prompt marked for prompt caching, Message Batches for large runs. Every call first takes a
token from the shared "claude" rate limit (Redis); a 429 or overload puts the whole family in a cooldown for
Retry-After seconds (a simple circuit breaker), so parallel runs back off together.

FakeProvider - deterministic answers built from the request's context, for CI and the test stand. Tests can
script failures (429, 5xx, timeouts, invalid JSON) and batch behaviour (out of order, partial failure).
"""

import json
import random
from collections.abc import Iterator
from dataclasses import dataclass, field

from django.conf import settings

from apps.core import ratelimit


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class Completion:
    data: dict | None
    usage: Usage
    model: str
    request_id: str = ""
    stop_reason: str = "end_turn"
    text: str = ""


@dataclass
class Request:
    """One structured-output call. `context` is what the fake provider answers from; Claude reads `prompt`."""

    kind: str  # blueprint | content | translation | design | structure | test | a registered kind (FAKE_ANSWERS)
    model: str
    system: str
    prompt: str
    schema: dict
    max_tokens: int = 16000
    effort: str = "medium"
    context: dict = field(default_factory=dict)
    custom_id: str = ""


class ProviderError(Exception):
    """transient: worth retrying later (429, overload, 5xx, network). Otherwise the request itself is wrong."""

    def __init__(self, message: str, *, transient: bool, retry_after: float = 0):
        super().__init__(message)
        self.transient = transient
        self.retry_after = retry_after


def backoff(attempt: int, base: float = 30, cap: float = 900) -> float:
    """Exponential backoff with full jitter, for StepRetry countdowns."""
    return random.uniform(base / 2, min(cap, base * 2**attempt))


class Provider:
    name = "base"

    def complete_json(self, request: Request) -> Completion:
        raise NotImplementedError

    def count_tokens(self, request: Request) -> int:
        raise NotImplementedError

    def submit_batch(self, requests: list[Request]) -> str:
        raise NotImplementedError

    def batch_status(self, batch_id: str) -> str:
        """in_progress | canceling | ended"""
        raise NotImplementedError

    def batch_results(self, batch_id: str) -> Iterator[tuple[str, Completion | ProviderError]]:
        raise NotImplementedError

    def cancel_batch(self, batch_id: str) -> None:
        raise NotImplementedError


def _parse(text: str) -> dict | None:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --- Claude ---------------------------------------------------------------------------------------------


class ClaudeProvider(Provider):
    name = "claude"

    def __init__(self, account=None):
        from apps.ai.models import ClaudeAccount

        self.account = account or ClaudeAccount.current()

    def _client(self):
        return self.account.client().with_options(
            timeout=settings.AIGEN_REQUEST_TIMEOUT, max_retries=settings.AIGEN_SDK_RETRIES
        )

    @staticmethod
    def _params(r: Request) -> dict:
        return {
            "model": r.model,
            "max_tokens": r.max_tokens,
            # the stable instructions first and cached; the per-page prompt after the breakpoint
            "system": [{"type": "text", "text": r.system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": r.prompt}],
            "output_config": {"format": {"type": "json_schema", "schema": r.schema}, "effort": r.effort},
        }

    @staticmethod
    def _completion(message) -> Completion:
        u = message.usage
        text = "".join(b.text for b in message.content if b.type == "text")
        return Completion(
            data=_parse(text),
            usage=Usage(
                input_tokens=u.input_tokens or 0,
                output_tokens=u.output_tokens or 0,
                cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
                cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            ),
            model=message.model,
            request_id=getattr(message, "_request_id", "") or "",
            stop_reason=message.stop_reason or "",
            text=text,
        )

    def _error(self, exc) -> ProviderError:
        import anthropic

        if isinstance(exc, anthropic.RateLimitError):
            retry_after = float(exc.response.headers.get("retry-after") or 60)
            ratelimit.set_cooldown("claude", retry_after)
            return ProviderError(
                f"Claude rate limit: retry in {retry_after:.0f}s", transient=True, retry_after=retry_after
            )
        if isinstance(exc, anthropic.APIStatusError):
            if exc.status_code >= 500 or exc.status_code == 529:
                ratelimit.set_cooldown("claude", 30)
                return ProviderError(f"Claude unavailable ({exc.status_code})", transient=True, retry_after=30)
            return ProviderError(f"Claude refused the request ({exc.status_code}): {exc.message}", transient=False)
        if isinstance(exc, anthropic.APIConnectionError):  # includes timeouts
            return ProviderError(f"Network error talking to Claude: {exc}", transient=True, retry_after=30)
        return ProviderError(str(exc), transient=False)

    def complete_json(self, request: Request) -> Completion:
        import anthropic

        ratelimit.acquire("claude")
        try:
            message = self._client().beta.messages.create(
                **self._params(request),
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # a safety decline is re-run on a fallback model in the same call
            )
        except anthropic.APIError as exc:
            raise self._error(exc) from exc
        return self._completion(message)

    def count_tokens(self, request: Request) -> int:
        import anthropic

        params = self._params(request)
        try:
            result = self._client().messages.count_tokens(
                model=params["model"], system=params["system"], messages=params["messages"]
            )
        except anthropic.APIError as exc:
            raise self._error(exc) from exc
        return result.input_tokens

    def submit_batch(self, requests: list[Request]) -> str:
        import anthropic
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request as BatchRequest

        ratelimit.acquire("claude")
        try:
            batch = self._client().messages.batches.create(
                requests=[
                    BatchRequest(custom_id=r.custom_id, params=MessageCreateParamsNonStreaming(**self._params(r)))
                    for r in requests
                ]
            )
        except anthropic.APIError as exc:
            raise self._error(exc) from exc
        return batch.id

    def batch_status(self, batch_id: str) -> str:
        import anthropic

        try:
            return self._client().messages.batches.retrieve(batch_id).processing_status
        except anthropic.APIError as exc:
            raise self._error(exc) from exc

    def batch_results(self, batch_id: str) -> Iterator[tuple[str, Completion | ProviderError]]:
        import anthropic

        try:
            for item in self._client().messages.batches.results(batch_id):
                result = item.result
                if result.type == "succeeded":
                    yield item.custom_id, self._completion(result.message)
                elif result.type == "errored":
                    invalid = getattr(result.error, "type", "") == "invalid_request"
                    yield item.custom_id, ProviderError(f"Batch request failed: {result.error}", transient=not invalid)
                else:  # canceled | expired: never ran, safe to send again
                    yield item.custom_id, ProviderError(f"Batch request {result.type}", transient=True)
        except anthropic.APIError as exc:
            raise self._error(exc) from exc

    def cancel_batch(self, batch_id: str) -> None:
        import anthropic

        try:
            self._client().messages.batches.cancel(batch_id)
        except anthropic.APIError as exc:
            raise self._error(exc) from exc


# --- fake -----------------------------------------------------------------------------------------------


# Other apps' request kinds: kind → answer(context). Registered by the app that sends them (its AppConfig.ready).
FAKE_ANSWERS: dict = {}


def register_fake(kind: str, answer) -> None:
    FAKE_ANSWERS[kind] = answer


class FakeProvider(Provider):
    """Answers from the request context. `script` (class-level) holds failures to raise, in order."""

    name = "fake"
    script: list = []  # items: ProviderError | "invalid_json" | "bad_blueprint" | callable(Request) -> dict
    calls: list[Request] = []
    batches: dict[str, dict] = {}
    polls_until_ended = 1
    batch_failures: set[str] = set()  # custom_ids answered with a transient error

    @classmethod
    def reset(cls):
        cls.script, cls.calls, cls.batches, cls.batch_failures = [], [], {}, set()
        cls.polls_until_ended = 1

    def _answer(self, r: Request) -> Completion:
        FakeProvider.calls.append(r)
        if FakeProvider.script:
            item = FakeProvider.script.pop(0)
            if isinstance(item, ProviderError):
                raise item
            if item == "invalid_json":
                return Completion(data=None, usage=Usage(100, 10), model=r.model, text="{not json")
            if item == "bad_blueprint":
                data = fake_blueprint(r.context)
                data["pages"] = data["pages"][:-1]
                return Completion(data=data, usage=Usage(500, 300), model=r.model, text=json.dumps(data))
            if callable(item):
                data = item(r)
                return Completion(data=data, usage=Usage(400, 400), model=r.model, text=json.dumps(data))
        data = {
            "blueprint": fake_blueprint,
            "content": fake_content,
            "translation": fake_translation,
            "design": fake_design,
            "structure": fake_structure,
            "test": lambda c: {"ok": True},
            **FAKE_ANSWERS,
        }[r.kind](r.context)
        out = len(json.dumps(data)) // 4
        return Completion(
            data=data,
            usage=Usage(len(r.system + r.prompt) // 4, out, cache_read_tokens=200),
            model=r.model,
            request_id=f"req_fake_{len(FakeProvider.calls)}",
            text=json.dumps(data),
        )

    def complete_json(self, request: Request) -> Completion:
        return self._answer(request)

    def count_tokens(self, request: Request) -> int:
        return len(request.system + request.prompt) // 4

    def submit_batch(self, requests: list[Request]) -> str:
        batch_id = f"msgbatch_fake_{len(FakeProvider.batches) + 1}"
        FakeProvider.batches[batch_id] = {"requests": list(requests), "polls": 0, "canceled": False}
        return batch_id

    def batch_status(self, batch_id: str) -> str:
        b = FakeProvider.batches[batch_id]
        b["polls"] += 1
        return "ended" if b["canceled"] or b["polls"] >= FakeProvider.polls_until_ended else "in_progress"

    def batch_results(self, batch_id: str) -> Iterator[tuple[str, Completion | ProviderError]]:
        b = FakeProvider.batches[batch_id]
        for r in reversed(b["requests"]):  # out of order on purpose: results are matched by custom_id
            if b["canceled"]:
                yield r.custom_id, ProviderError("Batch request canceled", transient=True)
            elif r.custom_id in FakeProvider.batch_failures:
                yield r.custom_id, ProviderError("Batch request failed: overloaded", transient=True)
            else:
                yield r.custom_id, self._answer(r)

    def cancel_batch(self, batch_id: str) -> None:
        FakeProvider.batches[batch_id]["canceled"] = True


def fake_blueprint(ctx: dict) -> dict:
    mix = ctx["mix"]
    topic = ctx.get("topic", "topic")
    cats = [
        {
            "id": f"cat-{i + 1}",
            "title": f"{topic} — section {i + 1}",
            "slug": f"section-{i + 1}",
            "description": f"Section {i + 1}",
        }
        for i in range(mix.get("category", 0))
    ]
    pages = []
    pool = list(ctx.get("keywords") or [])
    for page_type, n in mix.items():
        for i in range(n):
            pid = page_type if n == 1 and page_type != "article" else f"{page_type}-{i + 1}"
            cat = (
                cats[i % len(cats)]["id"]
                if cats and page_type == "article"
                else cats[i]["id"]
                if page_type == "category"
                else ""
            )
            title = {
                "home": ctx.get("brand_name", "Home"),
                "about": "About us",
                "legal": "Privacy policy",
                "contact": "Contacts",
            }.get(page_type, f"{topic}: {page_type} {i + 1}")
            pages.append(
                {
                    "id": pid,
                    "page_type": page_type,
                    "category_id": cat,
                    "title": title,
                    "slug": title,
                    "intent": "inform",
                    "brief": f"A {page_type} page about {topic}",
                    "outline": ["Introduction", "Details"],
                    "meta_description": f"{title}.",
                    "keywords": [pool.pop(0)] if pool and page_type in ("home", "category", "article") else [],
                }
            )
    return {
        "tagline": f"About {topic}",
        "description": f"A site about {topic}",
        "categories": cats,
        "pages": pages,
        "navigation": [p["id"] for p in pages if p["page_type"] == "category"][:5],
    }


def fake_translation(ctx: dict) -> dict:
    locale = ctx.get("locale", "en")
    media = [{"alt": f"[{locale}] {m['alt']}", "caption": m["caption"] and f"[{locale}] {m['caption']}"}
             for m in ctx.get("media") or []]  # fmt: skip
    return {**fake_content(ctx), "media": media}


def fake_content(ctx: dict) -> dict:
    structure = ctx.get("seo_structure") or []
    title = structure[0]["text"] if structure else ctx.get("title", "Page")
    if ctx.get("seo_primary") and not structure:
        title = f"{ctx['seo_primary']}: {title}"
    locale = ctx.get("locale", "en")
    words = {"short": 2, "medium": 4, "long": 8}.get(ctx.get("length", "medium"), 4)
    lead = f"[{locale}] {title}."
    if ctx.get("seo_primary"):
        lead += f" {ctx['seo_primary']}."
    blocks = [
        {"type": "paragraph", "text": f"{lead} {ctx.get('brief', '')}", "level": 0, "items": [], "qa": [], "href": ""}
    ]
    headings = [(h["level"], h["text"]) for h in structure[1:]] or [(2, h) for h in ctx.get("outline") or ["Overview"]]
    for i, (level, heading) in enumerate(headings):
        blocks.append({"type": "heading", "text": heading, "level": level, "items": [], "qa": [], "href": ""})
        blocks.append(
            {
                "type": "paragraph",
                "text": " ".join(
                    f"{title} — point {i + 1}.{k + 1}, written for {ctx.get('audience') or 'readers'}."
                    for k in range(words)
                ),
                "level": 0,
                "items": [],
                "qa": [],
                "href": "",
            }
        )
    if ctx.get("seo_questions"):
        blocks.append(
            {
                "type": "faq",
                "text": "FAQ",
                "level": 0,
                "items": [],
                "qa": [{"q": q, "a": f"An answer about {q}"} for q in ctx["seo_questions"]],
                "href": "",
            }
        )
    return {
        "title": title if locale == ctx.get("primary_locale", locale) else f"{title} ({locale})",
        "summary": f"{title}: summary",
        "meta_description": f"{title} — {ctx.get('topic', '')}",
        "slug": ctx.get("slug") or title,
        "blocks": blocks,
        "claims": [],
    }


def fake_structure(ctx: dict) -> dict:
    """H1 on the primary keyword, then the competitors' H2s (deduplicated) with their H3s."""
    headings = [{"level": 1, "text": ctx.get("primary") or ctx.get("title", "Page")}]
    seen = set()
    for c in ctx.get("competitors") or []:
        for h in c.get("headings") or []:
            if h["level"] in (2, 3) and h["text"].lower() not in seen and len(headings) < 12:
                seen.add(h["text"].lower())
                headings.append({"level": h["level"] if headings[-1]["level"] >= 2 else 2, "text": h["text"]})
    if len(headings) == 1:
        headings.append({"level": 2, "text": "Overview"})
    return {"headings": headings, "notes": "Built from the competitors' sections."}


def fake_design(ctx: dict) -> dict:
    return {
        "primary_color": "#1f5f4a",
        "background_color": "#ffffff",
        "accent_color": "#c0693a",
        "font_heading": "serif-1",
        "font_body": "sans-1",
        "header": "split",
        "home_order": "cards-first",
        "hero_align": "left",
        "card_style": "outline",
        "footer": "split",
        "footer_tone": "dark",
        "radius": 6,
        "max_width": 1000,
        "font_size": 17,
        "line_height": 1.6,
        "heading_weight": 700,
        "custom_css": "",
        "header_buttons": [],
        "not_done": [],
    }


def get_provider() -> Provider:
    if settings.AIGEN_PROVIDER == "fake":
        return FakeProvider()
    return ClaudeProvider()
