"""Plain data types for a parsed help-center article. They can be inspected without the HTML."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockKind = Literal["paragraph", "list", "table", "code", "image"]


@dataclass
class ImageRef:
    image_id: str            # stable id (Freshdesk attachment id when available, else a URL hash)
    url: str
    alt: str = ""
    context_before: str = "" # nearby text: a screenshot is much less useful without it
    context_after: str = ""


@dataclass
class Block:
    kind: BlockKind
    text: str = ""                     # empty for images
    image: ImageRef | None = None
    header: str | None = None          # tables only: the header row, repeated when a table is split


@dataclass
class Section:
    heading: str | None                # None for the introduction before the first heading
    level: int = 2
    blocks: list[Block] = field(default_factory=list)


@dataclass
class ParsedArticle:
    article_id: str
    url: str
    title: str
    category: str | None = None
    category_id: str | None = None
    folder: str | None = None
    folder_id: str | None = None
    keywords: list[str] = field(default_factory=list)
    lastmod: str | None = None
    sections: list[Section] = field(default_factory=list)
    content_hash: str = ""
    warnings: list[str] = field(default_factory=list)   # e.g. "body_selector_fallback": surfaced, not hidden

    @property
    def images(self) -> list[ImageRef]:
        return [b.image for s in self.sections for b in s.blocks if b.image is not None]

    @property
    def text_length(self) -> int:
        return sum(len(b.text) for s in self.sections for b in s.blocks)
