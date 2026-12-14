"""Read and classify a sitemap.

A sitemap is only a list of URLs. This module never fetches anything: it turns XML text into
validated, de-duplicated entries so the (separately tested) crawler can decide what to download.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from urllib.parse import urlsplit, urlunsplit

from lxml import etree


class SitemapError(ValueError):
    """The sitemap is not valid XML or has an unexpected root element."""


class PageKind(str, Enum):
    HOME = "home"
    CATEGORY = "category"   # a "section", e.g. Finance
    FOLDER = "folder"       # a topic inside a category
    ARTICLE = "article"
    OTHER = "other"


_ARTICLE = re.compile(r"/support/solutions/articles/(\d+)(?:-[^/?#]*)?/?$")
_FOLDER = re.compile(r"/support/solutions/folders/(\d+)/?$")
_CATEGORY = re.compile(r"/support/solutions/(\d+)/?$")


@dataclass(frozen=True)
class SitemapEntry:
    url: str
    lastmod: str | None
    kind: PageKind
    item_id: str | None  # article / folder / category id taken from the URL


@dataclass
class ParsedSitemap:
    entries: list[SitemapEntry] = field(default_factory=list)
    child_sitemaps: list[str] = field(default_factory=list)   # set when the file is a sitemap *index*
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (url, reason) - nothing disappears silently

    @property
    def articles(self) -> list[SitemapEntry]:
        return [e for e in self.entries if e.kind is PageKind.ARTICLE]


def normalize_url(url: str) -> str | None:
    """Lower-case scheme/host and drop the fragment. Returns None for anything that is not http(s)."""
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def classify_url(url: str) -> tuple[PageKind, str | None]:
    path = urlsplit(url).path
    if m := _ARTICLE.search(path):
        return PageKind.ARTICLE, m.group(1)
    if m := _FOLDER.search(path):
        return PageKind.FOLDER, m.group(1)
    if m := _CATEGORY.search(path):
        return PageKind.CATEGORY, m.group(1)
    if path.rstrip("/").endswith("/support/home") or path.rstrip("/").endswith("/support/solutions"):
        return PageKind.HOME, None
    return PageKind.OTHER, None


def parse_sitemap(xml: str | bytes, allowed_hosts: set[str] | frozenset[str] | None = None) -> ParsedSitemap:
    """Parse sitemap XML. URLs on hosts outside ``allowed_hosts`` are skipped (never crawl off-site)."""
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    # No entity expansion / network access: the sitemap is untrusted input.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, recover=False)
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise SitemapError(f"Sitemap is not valid XML: {exc}") from exc

    root_name = etree.QName(root).localname
    result = ParsedSitemap()
    if root_name == "sitemapindex":
        for loc in root.iterfind(".//{*}sitemap/{*}loc"):
            if loc.text and (u := normalize_url(loc.text)):
                result.child_sitemaps.append(u)
        return result
    if root_name != "urlset":
        raise SitemapError(f"Unexpected sitemap root element <{root_name}>")

    seen: set[str] = set()
    hosts = {h.lower() for h in allowed_hosts} if allowed_hosts else None
    for node in root.iterfind("{*}url"):
        raw = (node.findtext("{*}loc") or "").strip()
        url = normalize_url(raw) if raw else None
        if url is None:
            result.skipped.append((raw, "invalid or non-http(s) URL"))
            continue
        if hosts is not None and urlsplit(url).netloc not in hosts:
            result.skipped.append((url, "host not allowed"))
            continue
        if url in seen:
            result.skipped.append((url, "duplicate"))
            continue
        seen.add(url)
        kind, item_id = classify_url(url)
        lastmod = (node.findtext("{*}lastmod") or "").strip() or None
        result.entries.append(SitemapEntry(url=url, lastmod=lastmod, kind=kind, item_id=item_id))
    return result
