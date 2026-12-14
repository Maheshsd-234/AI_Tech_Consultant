"""Turn one help-center HTML page into a ParsedArticle.

Goals (from the brief): keep title, headings, lists, tables, steps and screenshots *with their
surrounding text*; drop navigation, banners, feedback boxes and related-article lists that would
pollute retrieval.

The site is a Freshdesk Solution Center. Content screenshots live on the Freshdesk attachment CDN
and have no alt text; promo banners live elsewhere. The CSS selectors below are *configurable
candidates*, tried in order, with a heuristic fallback that records a warning - validate them
against real pages with ``python -m knowledge_brain.cli inspect <url>`` before a full crawl.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .models import Block, ImageRef, ParsedArticle, Section


class ParseError(ValueError):
    """The page could not be turned into an article (isolated per page; never stops a crawl)."""


BODY_SELECTORS = (".article-body", "#article-body", "[itemprop=articleBody]", ".article-content", "article")
# Everything that is page chrome rather than article content.
NOISE_SELECTORS = (
    "script", "style", "noscript", "nav", "header", "footer", "form", "button", "iframe", "svg",
    "[class*=feedback]", "[class*=article-vote]", "[class*=related]", "[class*=helpful]",
    "[class*=breadcrumb]", ".hide", "[hidden]",
)
END_MARKERS = re.compile(r"was this article helpful", re.I)
BOILERPLATE_LINES = (
    re.compile(r"^link:\s*https?://", re.I),                     # "Link: <permalink>" under the title
    re.compile(r"^for additional assistance", re.I),
    re.compile(r"^email support@", re.I),
)
# Content screenshots are Freshdesk attachments; everything else (banners, tracking pixels) is noise.
CONTENT_IMAGE = re.compile(r"/attachments/production/(\d+)/", re.I)
CATEGORY_HREF = re.compile(r"/support/solutions/(\d+)/?$")
FOLDER_HREF = re.compile(r"/support/solutions/folders/(\d+)/?$")
HEADINGS = {"h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
INLINE = {"a", "span", "strong", "b", "em", "i", "u", "small", "sup", "sub", "code", "mark", "font", "abbr", "label"}
CONTEXT_CHARS = 300


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u00a0", " ")).strip()


def _is_boilerplate(text: str) -> bool:
    return any(p.search(text) for p in BOILERPLATE_LINES)


class _Builder:
    def __init__(self, title: str, base_url: str):
        self.title = title
        self.base_url = base_url
        self.sections: list[Section] = [Section(heading=None, level=1)]

    @property
    def current(self) -> Section:
        return self.sections[-1]

    def heading(self, level: int, text: str) -> None:
        text = _clean(text)
        if not text or text.lower() == self.title.lower():
            return
        if not self.current.blocks and self.current.heading is None and len(self.sections) == 1:
            self.sections[0] = Section(heading=text, level=level)   # no intro text: reuse the empty section
        else:
            self.sections.append(Section(heading=text, level=level))

    def text(self, kind: str, text: str, header: str | None = None) -> None:
        text = text.strip() if kind in ("list", "table", "code") else _clean(text)
        if text and not _is_boilerplate(text):
            self.current.blocks.append(Block(kind=kind, text=text, header=header))  # type: ignore[arg-type]

    def image(self, tag: Tag) -> None:
        src = tag.get("src") or tag.get("data-src") or ""
        if not src or src.startswith("data:"):
            return
        url = urljoin(self.base_url, src)
        m = CONTENT_IMAGE.search(url)
        if not m:
            return   # decorative / promo / tracking image
        ref = ImageRef(image_id=m.group(1), url=url, alt=_clean(tag.get("alt") or tag.get("title") or ""))
        self.current.blocks.append(Block(kind="image", image=ref))


def _list_blocks(lst: Tag, b: _Builder) -> None:
    """Emit a list as text. A list item that carries a screenshot ends the current list block, so the
    image stays adjacent to the step it illustrates."""
    ordered = lst.name == "ol"
    number = int(lst.get("start", 1)) if ordered and str(lst.get("start", "")).isdigit() else 1
    lines: list[str] = []

    def flush() -> None:
        b.text("list", "\n".join(lines))
        lines.clear()

    def walk(ul: Tag, depth: int, counter: int) -> int:
        is_ol = ul.name == "ol"
        for li in ul.find_all("li", recursive=False):
            own = BeautifulSoup(str(li), "lxml").find("li") or li
            for nested in own.find_all(["ul", "ol"]):
                nested.extract()
            imgs = own.find_all("img")
            for im in imgs:
                im.extract()
            text = _clean(own.get_text(" "))
            prefix = f"{counter}." if is_ol else "-"
            if text:
                lines.append(f"{'  ' * depth}{prefix} {text}")
            counter += 1
            for nested_list in li.find_all(["ul", "ol"], recursive=False):
                walk(nested_list, depth + 1, 1)
            if imgs:
                flush()
                for im in imgs:
                    b.image(im)
        return counter

    walk(lst, 0, number)
    flush()


def _table_block(table: Tag, b: _Builder) -> None:
    rows: list[str] = []
    for tr in table.find_all("tr"):
        cells = [_clean(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(" | ".join(cells))
    if rows:
        b.text("table", "\n".join(rows), header=rows[0])


def _walk(node: Tag, b: _Builder) -> None:
    buf: list[str] = []

    def flush() -> None:
        b.text("paragraph", " ".join(buf))
        buf.clear()

    for child in node.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            buf.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name
        if name == "br":
            flush()
        elif name == "img":
            flush()
            b.image(child)
        elif name in HEADINGS:
            flush()
            b.heading(HEADINGS[name], child.get_text(" "))
        elif name == "h1":
            flush()
        elif name in ("ul", "ol"):
            flush()
            _list_blocks(child, b)
        elif name == "table":
            flush()
            _table_block(child, b)
        elif name == "pre":
            flush()
            b.text("code", child.get_text())
        elif name in INLINE and not child.find(["img", "ul", "ol", "table", "p", "div"]):
            buf.append(child.get_text(" "))
        else:   # div, p, section, figure, blockquote, or an inline wrapper around block content
            flush()
            _walk(child, b)
            flush()
    flush()


def _find_body(soup: BeautifulSoup, h1: Tag | None, warnings: list[str]) -> Tag:
    for sel in BODY_SELECTORS:
        node = soup.select_one(sel)
        if node is not None and node.get_text(strip=True):
            return node
    # Heuristic fallback: climb from the title until the container holds a meaningful amount of text.
    warnings.append("body_selector_fallback")
    if h1 is not None:
        node: Tag | None = h1.parent
        while node is not None and node.name not in ("body", "html") and len(node.get_text(strip=True)) < 200:
            node = node.parent
        if node is not None:
            return node
    body = soup.body or soup
    return body  # type: ignore[return-value]


def _strip_noise(body: Tag) -> None:
    for sel in NOISE_SELECTORS:
        for el in body.select(sel):
            el.decompose()
    # Everything from "Was this article helpful?" onwards is feedback UI / related articles.
    marker = body.find(string=END_MARKERS)
    if marker is not None:
        top: Tag | NavigableString = marker
        while top.parent is not None and top.parent is not body:
            top = top.parent
        for sibling in list(top.next_siblings):
            if isinstance(sibling, Tag):
                sibling.decompose()
            else:
                sibling.extract()
        if isinstance(top, Tag):
            top.decompose()


def _link_context(sections: list[Section]) -> None:
    """Attach the nearest text before/after each screenshot (within its section, falling back to the heading)."""
    for sec in sections:
        for i, blk in enumerate(sec.blocks):
            if blk.image is None:
                continue
            before = next((b.text for b in reversed(sec.blocks[:i]) if b.kind != "image" and b.text), "")
            after = next((b.text for b in sec.blocks[i + 1:] if b.kind != "image" and b.text), "")
            blk.image.context_before = (before or sec.heading or "")[-CONTEXT_CHARS:]
            blk.image.context_after = after[:CONTEXT_CHARS]


def _hash(article: ParsedArticle) -> str:
    """Hash of meaningful content only (no CSRF tokens, view counts, timestamps)."""
    payload = {
        "t": article.title, "c": article.category, "f": article.folder,
        "s": [
            {"h": s.heading, "b": [[b.kind, b.text, b.image.image_id if b.image else None] for b in s.blocks]}
            for s in article.sections
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _breadcrumb(h1: Tag | None) -> dict[str, str | None]:
    out: dict[str, str | None] = {"category": None, "category_id": None, "folder": None, "folder_id": None}
    if h1 is None:
        return out
    for a in h1.find_all_previous("a", href=True):   # nearest anchor first
        href = urlsplit(a["href"]).path
        text = _clean(a.get_text(" "))
        if out["folder"] is None and (m := FOLDER_HREF.search(href)):
            out["folder"], out["folder_id"] = text or None, m.group(1)
        elif out["category"] is None and (m := CATEGORY_HREF.search(href)):
            out["category"] = re.sub(r"^section:\s*", "", text, flags=re.I) or None
            out["category_id"] = m.group(1)
        if out["folder"] and out["category"]:
            break
    return out


def parse_article(html: str, url: str, lastmod: str | None = None) -> ParsedArticle:
    soup = BeautifulSoup(html, "lxml")
    warnings: list[str] = []

    # Breadcrumb links live above the title, so read them before any noise stripping.
    h1 = soup.find("h1")
    crumbs = _breadcrumb(h1)

    title = _clean(h1.get_text(" ")) if h1 else ""
    if not title and (og := soup.find("meta", attrs={"property": "og:title"})):
        title = _clean(og.get("content", ""))
    if not title and soup.title:
        title = _clean(soup.title.get_text().split("|")[0])
    if not title:
        raise ParseError("no title found")

    m = re.search(r"/articles/(\d+)", url)
    canonical = soup.find("link", rel="canonical")
    if not m and canonical:
        m = re.search(r"/articles/(\d+)", canonical.get("href", ""))
    if not m:
        raise ParseError("cannot determine article id from URL")

    body = _find_body(soup, h1, warnings)
    _strip_noise(body)

    builder = _Builder(title=title, base_url=url)
    _walk(body, builder)
    sections = [s for s in builder.sections if s.blocks or s.heading]
    if not sections or not any(b.text or b.image for s in sections for b in s.blocks):
        raise ParseError("article body is empty")

    kw_tag = soup.find("meta", attrs={"name": "keywords"})
    keywords = [k.strip() for k in (kw_tag.get("content", "") if kw_tag else "").split(",") if k.strip()]

    _link_context(sections)
    article = ParsedArticle(
        article_id=m.group(1), url=url, title=title, lastmod=lastmod, keywords=keywords,
        sections=sections, warnings=warnings, **crumbs,
    )
    article.content_hash = _hash(article)
    return article
