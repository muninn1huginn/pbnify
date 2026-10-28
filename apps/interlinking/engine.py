"""What a run does: read the live release, report on its links, propose links, put approved ones into the pages'
text, publish them as the site's settings say, and take a run's links out again.

    analyze(site, run)                    the release scanned (crawl), the graph's problems (graph), stored
    plan(site, run, release, analysis)    proposals within the settings' limits, each with its anchor found
    apply(site, run, suggestions, user)   the links put in, a revision per page (or only shown: dry_run)
    rollback(site, run, undone, user)     the pages a run changed, back as they were (or the link taken out)
    preview(suggestion)                   the block before and after, nothing saved

Every change goes through the page's content source (adapters): its revision, its check that nobody saved the page
meanwhile, its publishing. A proposal is never made twice for the same two pages while one is open or applied,
and a page that links to the target already gets no second link: running again changes nothing that is done.
"""

from collections import Counter, defaultdict

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.builder.dom import parse
from apps.core.models import AuditLog

from . import anchors, crawl, graph, insert
from .adapters import BlocksAdapter, HtmlAdapter, PageText, adapter_for
from .index import Index
from .models import ACTIVE, InterlinkSettings, LinkEdge, LinkPage, LinkRun, LinkSuggestion

S = LinkSuggestion.Status
ORPHAN_BOOST = 0.5  # a page no other page links to comes first
TEXTLESS_BOOST = 0.25  # one only menus link to, next
COPY = 0.9  # texts this alike are one page under two addresses (no canonical between them): never linked
COPY_MIN_WORDS = 10  # a page with less text is a stub (a "loading…" redirect page), alike others for being empty


# --- analyze ---------------------------------------------------------------------------------------------------


def in_scope(path: str, cfg: InterlinkSettings) -> bool:
    if cfg.include_paths and not any(path.startswith(p) for p in cfg.include_paths):
        return False
    return not any(path.startswith(p) for p in cfg.exclude_paths or [])


def _page_types(site, adapter, paths) -> dict[str, str]:
    types = adapter.page_types() if isinstance(adapter, BlocksAdapter) else {}
    return {p: "home" if p == "/" else types.get(p) or "page" for p in paths}


def persist(site, release: crawl.Release, analysis: graph.Analysis, *, editable: set[str],
            types: dict[str, str], keywords: dict[str, list[str]]) -> None:  # fmt: skip
    """The scan as the site's pages and links: rows of pages no longer served go, the links are written again."""
    now = timezone.now()
    fields = ["file", "canonical", "noindex", "title", "description", "h1", "headings", "terms", "words", "lang",
              "content_hash", "keywords", "page_type", "in_sitemap", "editable", "inbound", "content_inbound",
              "outbound", "content_outbound", "external_links", "depth", "scanned_at"]  # fmt: skip
    with transaction.atomic():
        LinkPage.objects.filter(site=site).exclude(path__in=list(release.pages)).delete()
        existing = {r.path: r for r in LinkPage.objects.filter(site=site)}
        rows, changed = [], []
        for path, page in release.pages.items():
            c = analysis.counts[path]
            row = existing.get(path) or LinkPage(site=site, path=path)
            before = [getattr(row, f) for f in fields] if row.pk else None
            row.file, row.canonical, row.noindex = page.file, page.canonical, page.noindex
            row.title, row.description, row.h1, row.headings = page.title, page.description, page.h1, page.headings
            row.terms, row.words, row.lang, row.content_hash = page.terms, page.words, page.lang, page.content_hash
            row.keywords, row.page_type = keywords.get(path, []), types.get(path, "page")
            row.in_sitemap, row.editable = path in release.sitemap, path in editable
            row.inbound, row.content_inbound = len(c.inbound), len(c.content_inbound)
            row.outbound, row.content_outbound = len(c.outbound), len(c.content_outbound)
            row.external_links, row.depth = page.external_links, c.depth
            if not page.reused or row.pk is None:
                row.scanned_at = now
            rows.append(row)
            if before is not None and before != [getattr(row, f) for f in fields]:
                changed.append(row)  # a page nothing changed on is not written again (thousands on a large site)
        LinkPage.objects.bulk_create([r for r in rows if r.pk is None], batch_size=500)
        LinkPage.objects.bulk_update(changed, fields, batch_size=500)
        ids = dict(LinkPage.objects.filter(site=site).values_list("path", "pk"))
        LinkEdge.objects.filter(site=site).delete()
        LinkEdge.objects.bulk_create([
            LinkEdge(site=site, source_id=ids[page.path], target_path=link.target[:1000],
                     target_id=ids.get(link.final), anchor=link.anchor, in_main=link.in_main,
                     in_content=link.in_content, rel=link.rel,
                     status=link.status, hops=link.hops, final_path=link.final[:1000], count=min(link.count, 32767))
            for page in release.pages.values() for link in page.links
        ], batch_size=1000)  # fmt: skip


def mark_live(site, release: crawl.Release) -> int:
    """Applied links the live release now has: published (the check after publication)."""
    n = 0
    for s in LinkSuggestion.objects.filter(site=site, status=S.APPLIED):
        page = release.pages.get(s.source_path)
        live = page is not None and any(link.final == s.target_path for link in page.links if link.in_content)
        if live != bool(s.change.get("live")):
            s.change = {**s.change, "live": live, "checked_release": release.name}
            s.save(update_fields=["change", "updated_at"])
            n += live
    return n


def analyze(site, run: LinkRun, *, full: bool = False, heartbeat=None) -> tuple[crawl.Release, graph.Analysis]:
    cfg = InterlinkSettings.of(site)
    release = crawl.scan(site, full=full, cfg=cfg, heartbeat=heartbeat)
    analysis = graph.analyze(release, cfg)
    adapter = adapter_for(site)
    editable = set(adapter.statuses()) if adapter else set()
    keywords = adapter.keywords() if isinstance(adapter, BlocksAdapter) else {}
    if duplicates := copies(Index(release.pages, keywords), analysis.counts):
        # said in the problems, not only left out of the suggestions: a page under two addresses is the site's to
        # fix (a canonical, a redirect, or one of them removed), and until then it looks like a mere orphan
        analysis.issues.append(graph.issue(
            "duplicate_page", "warning", "These pages repeat another page's text under a second address: they get "
            "no links; give them a canonical or a redirect, or remove them", list(duplicates)))  # fmt: skip
    persist(site, release, analysis, editable=editable & set(release.pages),
            types=_page_types(site, adapter, release.pages), keywords=keywords)  # fmt: skip
    analysis.stats["live_links"] = mark_live(site, release)
    analysis.stats["editable"] = len(editable & set(release.pages))
    run.release, run.stats, run.issues = release.name, analysis.stats, analysis.issues
    run.save(update_fields=["release", "stats", "issues", "updated_at"])
    return release, analysis


def pages_from_db(site) -> dict[str, crawl.Page]:
    """The last scan's pages as the index reads them (a proposal edited after the run)."""
    return {r.path: crawl.Page(path=r.path, file=r.file, content_hash=r.content_hash, title=r.title,
                               description=r.description, canonical=r.canonical, noindex=r.noindex, h1=r.h1,
                               headings=r.headings, terms=r.terms, words=r.words, lang=r.lang)
            for r in LinkPage.objects.filter(site=site)}  # fmt: skip


def keywords_from_db(site) -> dict[str, list[str]]:
    return {path: kw for path, kw in LinkPage.objects.filter(site=site).values_list("path", "keywords") if kw}


# --- plan ------------------------------------------------------------------------------------------------------


def _brand(site) -> str:
    from apps.linkplacement.donors import site_name

    name = site_name(site)
    return "" if name == site.domain.name else name


def our_drafts(site) -> set[int]:
    """The revisions this engine made that are not published yet: a page whose draft is one of them may take
    more links (the operator's own drafts are left alone)."""
    return {s.change.get("after") for s in LinkSuggestion.objects.filter(site=site, status=S.APPLIED)
            if s.change.get("after")}  # fmt: skip


def linked(text: PageText, target: str, host: str) -> bool:
    """The page's text links to the target already (as written: the draft, not the release)."""
    for _, fragment in text.pieces:
        for a in insert.links_in(fragment):
            href = crawl.normalize(a.attrs.get("href", ""), text.path, host)
            if href is not None and not href.external and href.path == target:
                return True
    return False


def find_anchor(text: PageText, target: crawl.Page, index: Index, cfg: InterlinkSettings, *, lang: str, brand: str,
                keywords: list[str], taken: dict, used: Counter) -> tuple[str, anchors.Choice] | None:  # fmt: skip
    """The best anchor any piece of the page has: the settings' order of the types, then the first piece."""
    allowed = [t for t in cfg.anchor_types if t != "custom"]
    best = None
    for piece, fragment in text.pieces:
        choice = anchors.choose(fragment, target, index, lang=lang, allowed=allowed, brand=brand, keywords=keywords,
                                taken=taken.get(piece, set()), used=used,
                                repeat_share=cfg.anchor_repeat_share)  # fmt: skip
        if choice is None:
            continue
        rank = (bool(choice.warnings), allowed.index(choice.kind))
        if best is None or rank < best[0]:
            best = (rank, piece, choice)
    return (best[1], best[2]) if best else None


def copies(index: Index, counts: dict) -> set[str]:
    """Pages that are another page's copy (texts COPY alike): of each such pair, the one fewer pages link to (else
    the longer address). A link to it would send readers and search engines to the duplicate."""

    def rank(p):
        return len(counts[p].inbound) if p in counts else 0, -len(p), p

    groups = defaultdict(list)  # only pages with the same heaviest words can be copies: not every pair is compared
    for p, page in index.pages.items():
        if index.vectors[p] and page.words >= COPY_MIN_WORDS:
            groups[index.heaviest(p)].append(p)
    return {p for group in groups.values() for p in group for q in group
            if rank(q) > rank(p) and index.alike(p, q) >= COPY}  # fmt: skip


def plan(site, run: LinkRun, release: crawl.Release, analysis: graph.Analysis) -> list[LinkSuggestion]:
    cfg = InterlinkSettings.of(site)
    adapter = adapter_for(site)
    if adapter is None:
        run.result = {**run.result, "plan": "the site has no content source: its pages cannot take links"}
        return []
    rows = {r.path: r for r in LinkPage.objects.filter(site=site)}
    pages = release.pages
    keywords = keywords_from_db(site)
    index = Index(pages, keywords)
    weights = cfg.normalized_weights()
    host, brand = site.domain.name, _brand(site)
    statuses = adapter.statuses()
    ours = our_drafts(site)

    duplicates = copies(index, analysis.counts)

    def target_ok(p: str) -> bool:
        r = rows.get(p)
        return (r is not None and p not in duplicates and in_scope(p, cfg) and not r.canonical
                and (cfg.link_noindex or not r.noindex)
                and (not cfg.page_types or r.page_type in cfg.page_types))  # fmt: skip

    sources = [p for p, r in rows.items() if r.editable and target_ok(p) and r.content_outbound < cfg.max_content_links]
    taken_pairs = set(LinkSuggestion.objects.filter(site=site, status__in=[*ACTIVE, S.REJECTED])
                      .values_list("source_path", "target_path"))  # fmt: skip
    candidates = []
    for src in sources:
        lang = pages[src].lang
        for tgt in index.related(src):
            if (src, tgt) in taken_pairs or tgt in analysis.counts[src].outbound or not target_ok(tgt):
                continue
            if pages[tgt].lang != lang:
                continue
            scored = index.score(src, tgt, weights)
            if scored.score < cfg.min_score:
                continue
            c = analysis.counts[tgt]
            boost, why = 1.0, []
            if not c.inbound:
                boost, why = boost + ORPHAN_BOOST, ["no other page links to it"]
            elif not c.content_inbound:
                boost, why = boost + TEXTLESS_BOOST, ["only menus link to it"]
            candidates.append((scored.score * boost, src, tgt, scored, why))
    candidates.sort(key=lambda c: (-c[0], c[1], c[2]))

    used = defaultdict(Counter)
    for e in LinkEdge.objects.filter(site=site, in_content=True).exclude(final_path=""):
        used[e.final_path][e.anchor.casefold()] += e.count
    per_source, per_target, made = Counter(), Counter(), []
    sentences: dict[str, set] = defaultdict(set)  # the sentences each target is linked from in this run
    texts: dict[str, PageText | None] = {}
    taken: dict[str, dict] = defaultdict(dict)
    skipped = Counter({"copies of another page, left out": len(duplicates)} if duplicates else {})
    for _, src, tgt, scored, why in candidates:
        if len(made) >= cfg.max_links_per_run:
            break
        if per_source[src] >= cfg.max_links_per_source or per_target[tgt] >= cfg.max_links_per_target:
            continue
        if src not in texts:
            status = statuses.get(src, "")
            try:
                text = adapter.open(src)
            except ValidationError:
                text = None
            if text is not None and status == "draft" and text.base not in ours:
                skipped["the page has a draft in Content"] += 1
                text = None
            texts[src] = text
        text = texts[src]
        if text is None:
            continue
        if linked(text, tgt, host):
            skipped["its draft links to the page already"] += 1
            continue
        found = find_anchor(text, pages[tgt], index, cfg, lang=pages[src].lang, brand=brand,
                            keywords=keywords.get(tgt, []), taken=taken[src], used=used[tgt])  # fmt: skip
        if found is None:
            skipped["no words of the text fit as the anchor"] += 1
            continue
        piece, choice = found
        sentence = " ".join(choice.match.context.split()).casefold()
        if sentence in sentences[tgt]:  # a block the pages repeat (a casino's blurb): one link from it, not one a page
            skipped["the same sentence on another page links there already"] += 1
            continue
        sentences[tgt].add(sentence)
        taken[src].setdefault(piece, set()).add(choice.match.block)
        used[tgt][choice.match.surface.casefold()] += 1
        warnings = list(choice.warnings)
        if rows[tgt].noindex:
            warnings.append("the target is noindex")
        try:
            with transaction.atomic():
                made.append(LinkSuggestion.objects.create(
                    site=site, run=run, source_path=src, target_path=tgt, anchor=choice.match.surface[:300],
                    anchor_type=choice.kind, context=choice.match.context, score=round(scored.score, 4),
                    signals=scored.signals, reasons=why + scored.reasons, warnings=warnings,
                    change={"piece": piece}))  # fmt: skip
        except IntegrityError:  # proposed meanwhile by another run
            continue
        per_source[src] += 1
        per_target[tgt] += 1
    run.result = {**run.result, "candidates": len(candidates), "proposed": len(made), "skipped": dict(skipped)}
    run.save(update_fields=["result", "updated_at"])
    return made


# --- apply -----------------------------------------------------------------------------------------------------


def _fail(s: LinkSuggestion, error: str, run: LinkRun | None = None) -> None:
    s.status, s.error = S.FAILED, error[:2000]
    s.applied_run = run
    s.save(update_fields=["status", "error", "applied_run", "updated_at"])


def _pieces_in_order(text: PageText, hint: str) -> list[tuple[str, str]]:
    return sorted(text.pieces, key=lambda p: p[0] != hint)


def _put_link(text: PageText, pieces: dict, s: LinkSuggestion, lang: str, taken: dict) -> tuple[str, insert.Match]:
    """The suggestion's link into the page's pieces (changed in place); the piece it went into and where. Unsafe,
    or ValueError when its words are not in the text any more."""
    href = insert.href_of(s.target_path)
    for piece, _ in _pieces_in_order(text, s.change.get("piece", "")):
        m = insert.find_text(pieces[piece], s.anchor, lang, taken=taken.get(piece, set()))
        if m is not None:
            pieces[piece] = insert.link(pieces[piece], m, href)
            taken.setdefault(piece, set()).add(m.block)
            return piece, m
    raise ValueError(f"“{s.anchor}” is no longer in a place of the text that may take a link")


def apply(site, run: LinkRun, suggestions: list[LinkSuggestion], user, *, dry_run: bool = False) -> dict:
    """The suggestions' links put into their pages, one new revision a page. A page saved by someone since it was
    read is not overwritten: its links fail and the rest go on."""
    adapter = adapter_for(site)
    out = {"pages": [], "applied": 0, "failed": 0, "dry_run": dry_run}
    if adapter is None:
        for s in suggestions:
            _fail(s, "the site has no content source", run)
        out["failed"] = len(suggestions)
        return out
    host = site.domain.name
    langs = dict(LinkPage.objects.filter(site=site).values_list("path", "lang"))
    ours = our_drafts(site)

    def fail(items: list[LinkSuggestion], error: str) -> None:
        """A dry run only says what would fail; a real one marks it."""
        out["failed"] += len(items)
        if not dry_run:
            for s in items:
                _fail(s, error, run)

    groups: dict[str, list[LinkSuggestion]] = defaultdict(list)
    for s in suggestions:
        groups[s.source_path].append(s)
    for path in sorted(groups):
        items = groups[path]
        row = {"path": path, "links": [], "error": ""}
        out["pages"].append(row)
        try:
            text = adapter.open(path)
        except ValidationError as exc:
            row["error"] = "; ".join(exc.messages)
            fail(items, row["error"])
            continue
        if text.status == "draft" and text.base not in ours:
            row["error"] = "the page has a draft in Content: publish or drop it first"
            fail(items, row["error"])
            continue
        pieces, taken, put, already = dict(text.pieces), {}, [], []
        lang = langs.get(path) or "en"
        for s in items:
            if linked(text, s.target_path, host):
                already.append(s)
                continue
            try:
                piece, _ = _put_link(text, pieces, s, lang, taken)
            except (insert.Unsafe, ValueError) as exc:
                row["links"].append({"id": s.pk, "target": s.target_path, "error": str(exc)})
                fail([s], str(exc))
                continue
            put.append((s, piece))
            row["links"].append({"id": s.pk, "target": s.target_path, "anchor": s.anchor, "piece": piece})
        changed = {piece: pieces[piece] for _, piece in put}
        problems = adapter.build_problems(text, changed) if changed else []
        if problems:
            row["error"] = "the page would not build: " + "; ".join(problems[:5])
            fail([s for s, _ in put], row["error"])
            continue
        if dry_run:
            out["applied"] += len(put) + len(already)
            continue
        after = text.base
        if changed:
            note = f"internal links: {', '.join(s.target_path for s, _ in put)}"[:255]
            try:
                after = adapter.write(text, changed, user, note)
            except (ValidationError, insert.Unsafe) as exc:
                row["error"] = "; ".join(getattr(exc, "messages", [str(exc)]))
                fail([s for s, _ in put], row["error"])
                continue
        now = timezone.now()
        for s, piece in put:
            s.status, s.applied_run, s.applied_at, s.error = S.APPLIED, run, now, ""
            s.change = {"kind": adapter.kind, "piece": piece, "before": text.base, "after": after,
                        "href": insert.href_of(s.target_path)}  # fmt: skip
            s.save(update_fields=["status", "applied_run", "applied_at", "error", "change", "updated_at"])
        for s in already:
            s.status, s.applied_run, s.applied_at = S.APPLIED, run, now
            s.change = {"kind": adapter.kind, "already": True, "href": insert.href_of(s.target_path)}
            s.save(update_fields=["status", "applied_run", "applied_at", "change", "updated_at"])
        out["applied"] += len(put) + len(already)
        row["revision"] = after
        if put:
            AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="internal_links_applied", path=path,
                            links=len(put), run=run.pk)  # fmt: skip
    if not dry_run:
        out["verified"] = verify(site, adapter, [s for s in suggestions if s.status == S.APPLIED])
    return out


def verify(site, adapter, applied: list[LinkSuggestion]) -> int:
    """The pages read back: each applied link is in the text (a link that is not is marked failed)."""
    ok, texts = 0, {}
    for s in applied:
        if s.source_path not in texts:
            texts[s.source_path] = adapter.open(s.source_path)
        if linked(texts[s.source_path], s.target_path, site.domain.name):
            ok += 1
        else:
            _fail(s, "the link is not in the page after it was saved", s.applied_run)
    return ok


def publish(site, paths: list[str], user) -> dict:
    """The changed pages published as the site's settings say, through the content source's own publish."""
    cfg = InterlinkSettings.of(site)
    if not paths:
        return {"published": False, "reason": "nothing changed"}
    if cfg.publish != InterlinkSettings.Publish.PUBLISH:
        return {"published": False, "reason": "left as drafts (the site's settings): publish them from Content"}
    adapter = adapter_for(site)
    if user is None or not adapter.source.can_publish(user):
        return {"published": False, "reason": "left as drafts: whoever started the run may not publish"}
    try:
        done = adapter.source.publish(sorted(set(paths)), user)
    except ValidationError as exc:
        return {"published": False, "reason": "; ".join(exc.messages)}
    return {"published": True, "job": done.get("job"), "paths": done.get("published", [])}


# --- rollback --------------------------------------------------------------------------------------------------


def rollback(site, run: LinkRun, undone: LinkRun, user) -> dict:
    """The links a run applied, out again. A page still at the revision the run made goes back to the one before
    it; a page changed since keeps the change and loses only the links (a new revision)."""
    adapter = adapter_for(site)
    applied = list(LinkSuggestion.objects.filter(applied_run=undone, status=S.APPLIED).order_by("source_path"))
    out = {"pages": [], "rolled_back": 0}
    groups = defaultdict(list)
    for s in applied:
        groups[s.source_path].append(s)
    for path, items in groups.items():
        row = {"path": path, "error": ""}
        out["pages"].append(row)
        mine = [s for s in items if not s.change.get("already")]
        try:
            if mine:
                after, before = mine[0].change.get("after"), mine[0].change.get("before")
                if adapter.current(path) == after:
                    row["revision"] = adapter.restore(path, before, user)
                    row["how"] = "back to the revision before the run"
                else:
                    text = adapter.open(path)
                    pieces, changed = dict(text.pieces), {}
                    for s in mine:
                        piece = s.change.get("piece", "")
                        new = insert.unlink(pieces.get(piece, ""), s.change.get("href", ""), s.anchor)
                        if new is not None:
                            pieces[piece] = changed[piece] = new
                    if changed:
                        row["revision"] = adapter.write(text, changed, user, f"internal links of run #{undone.pk} "
                                                                             "taken out")  # fmt: skip
                    row["how"] = "the links taken out of the page as it is now"
        except (ValidationError, insert.Unsafe) as exc:
            row["error"] = "; ".join(getattr(exc, "messages", [str(exc)]))
            continue
        for s in items:
            s.status = S.ROLLED_BACK
            s.change = {**s.change, "rolled_back_by": run.pk}
            s.save(update_fields=["status", "change", "updated_at"])
        out["rolled_back"] += len(items)
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="internal_links_rolled_back", run=undone.pk,
                    links=out["rolled_back"])  # fmt: skip
    return out


# --- one proposal ----------------------------------------------------------------------------------------------


def preview(s: LinkSuggestion) -> dict:
    """The block the link goes into, before and after, as markup to read (not to render); nothing saved."""
    adapter = adapter_for(s.site)
    if adapter is None:
        raise ValidationError("The site has no content source")
    text = adapter.open(s.source_path)
    lang = LinkPage.objects.filter(site=s.site, path=s.source_path).values_list("lang", flat=True).first() or "en"
    pieces = dict(text.pieces)
    if linked(text, s.target_path, s.site.domain.name):
        return {"already": True}
    try:
        piece, m = _put_link(text, pieces, s, lang, {})
    except (insert.Unsafe, ValueError) as exc:
        raise ValidationError(str(exc)) from exc
    before, after = dict(text.pieces)[piece], pieces[piece]
    start, end = 0, len(before)
    block = next((n for n in parse(before).iter() if n.start == m.block and n.tag in insert.BLOCKY - {"#document"}),
                 None)  # fmt: skip
    if block is not None:  # a restored page's region: only the block the link is in
        start, end = block.start, block.end
    added = len(after) - len(before)
    return {"piece": piece, "before": before[start:end], "after": after[start : end + added],
            "href": insert.href_of(s.target_path), "anchor": s.anchor}  # fmt: skip


def proposed_document(s: LinkSuggestion) -> dict:
    """A restored or migrated page's Content document with the suggestion's link in it (nothing saved)."""
    adapter = adapter_for(s.site)
    if not isinstance(adapter, HtmlAdapter):
        raise ValidationError("The site's pages are not HTML documents")
    text, pieces = _with_link(adapter, s)
    return adapter.document(text, pieces)


def page_preview(s: LinkSuggestion) -> str | None:
    """The whole source page with the link in it, as the site will show it: a restored or migrated page in
    Content's preview (the link put in as the page is served), an AI page in the next release's preview."""
    adapter = adapter_for(s.site)
    if adapter is None:
        raise ValidationError("The site has no content source")
    if isinstance(adapter, HtmlAdapter):
        from apps.api.preview import content_link_preview_url

        proposed_document(s)  # the link can go in: else say why now, not as a broken preview
        return content_link_preview_url(s.site_id, s.pk)
    text, pieces = _with_link(adapter, s)
    return adapter.source.preview_content(s.source_path, adapter.content(text, pieces))


def _with_link(adapter, s: LinkSuggestion) -> tuple[PageText, dict]:
    text = adapter.open(s.source_path)
    if linked(text, s.target_path, s.site.domain.name):
        raise ValidationError("The page links to the target already")
    lang = LinkPage.objects.filter(site=s.site, path=s.source_path).values_list("lang", flat=True).first() or "en"
    pieces = dict(text.pieces)
    try:
        _put_link(text, pieces, s, lang, {})
    except (insert.Unsafe, ValueError) as exc:
        raise ValidationError(str(exc)) from exc
    return text, pieces


def edit(s: LinkSuggestion, user, *, anchor: str | None = None, target: str | None = None) -> LinkSuggestion:
    """The operator's anchor (words the text has) or another target page (scored again, its anchor found)."""
    if s.status not in (S.PROPOSED, S.APPROVED):
        raise ValidationError("Only an open proposal can be edited")
    site = s.site
    adapter = adapter_for(site)
    if adapter is None:
        raise ValidationError("The site has no content source")
    text = adapter.open(s.source_path)
    lang = LinkPage.objects.filter(site=site, path=s.source_path).values_list("lang", flat=True).first() or "en"
    if target is not None and target != s.target_path:
        pages = pages_from_db(site)
        if target not in pages or target == s.source_path:
            raise ValidationError("The target is not another page of the site's last scan")
        if LinkSuggestion.objects.filter(site=site, source_path=s.source_path, target_path=target,
                                         status__in=ACTIVE).exclude(pk=s.pk).exists():  # fmt: skip
            raise ValidationError("This page has a proposal for that target already")
        cfg = InterlinkSettings.of(site)
        index = Index(pages, keywords_from_db(site))
        scored = index.score(s.source_path, target, cfg.normalized_weights())
        s.target_path, s.score, s.signals, s.reasons = target, round(scored.score, 4), scored.signals, scored.reasons
        s.warnings = [] if scored.score >= cfg.min_score else [f"scores {scored.score:.2f}, under the site's minimum"]
        if anchor is None:
            found = find_anchor(text, pages[target], index, cfg, lang=lang, brand=_brand(site),
                                keywords=keywords_from_db(site).get(target, []), taken={}, used=Counter())  # fmt: skip
            if found is not None:
                s.anchor, s.anchor_type = found[1].match.surface, found[1].kind
                s.context, s.change = found[1].match.context, {"piece": found[0]}
            else:
                s.warnings.append("no words of the text fit this target: edit the anchor")
    if anchor is not None:
        anchor = " ".join(anchor.split())
        if why := insert.readable(anchor):
            raise ValidationError(f"“{anchor}”: {why}")
        for piece, fragment in text.pieces:
            m = insert.find_text(fragment, anchor, lang)
            if m is not None:
                s.anchor, s.anchor_type, s.context, s.change = m.surface, "custom", m.context, {"piece": piece}
                break
        else:
            raise ValidationError(f"The page's text has no “{anchor}” in a place that may take a link")
    s.decided_by, s.decided_at = user, timezone.now()
    s.save()
    return s
