"""Split a parsed article into retrievable chunks.

Rules (from the brief):
  * split at headings first; each chunk carries title, URL, heading path and image references;
  * keep a step list and its intro together (never cut inside a list item or table row);
  * a split table repeats its header row in every part;
  * limited overlap only where a long section had to be split;
  * tiny sections merge into a neighbour instead of becoming useless one-line chunks.
Chunk ids are stable (``<article_id>:<ordinal>``), so re-ingesting an article replaces its chunks.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..ingestion.models import Block, ImageRef, ParsedArticle, Section


@dataclass(frozen=True)
class ChunkConfig:
    max_chars: int = 1800        # roughly 450 tokens: small enough to be specific, big enough to be useful
    min_chars: int = 250         # smaller sections are merged into a neighbour
    overlap_chars: int = 200     # only used when a single section must be split


@dataclass
class Chunk:
    chunk_id: str
    article_id: str
    ordinal: int
    title: str
    url: str
    heading_path: list[str]
    text: str                                   # what the reader / LLM sees
    image_ids: list[str] = field(default_factory=list)
    images: list[ImageRef] = field(default_factory=list)

    def embedding_text(self) -> str:
        """Text to embed / keyword-index: the heading path is prepended so 'Refunds' chunks from
        different articles stay distinguishable."""
        return " > ".join([self.title, *self.heading_path]) + "\n" + self.text


def _render(block: Block, descriptions: dict[str, str]) -> str:
    if block.image is None:
        return block.text
    desc = descriptions.get(block.image.image_id)
    return f"[Screenshot: {desc}]" if desc else ""


def _split_table(block: Block, limit: int) -> list[str]:
    """Split a long table by rows, repeating the header row in every part."""
    rows = block.text.split("\n")
    header, body = (rows[0], rows[1:]) if block.header and len(rows) > 1 else (None, rows)
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for row in body:
        if current and size + len(row) > limit:
            parts.append("\n".join(([header] if header else []) + current))
            current, size = [], 0
        current.append(row)
        size += len(row) + 1
    if current:
        parts.append("\n".join(([header] if header else []) + current))
    return parts


def _section_parts(section: Section, descriptions: dict[str, str], cfg: ChunkConfig) -> list[tuple[str, list[ImageRef]]]:
    """Return a section as one or more (text, images) parts of at most ~max_chars.

    Blocks are never cut in the middle (a list or step sequence stays whole; a long table is split by
    rows). When a section has to be split, the next part starts with the tail of the last paragraph."""
    parts: list[tuple[str, list[ImageRef]]] = []
    cur: list[str] = []
    images: list[ImageRef] = []
    size = 0
    fresh = 0          # units added since the last split (the overlap tail does not count)
    tail = ""

    def split() -> None:
        nonlocal cur, images, size, fresh
        parts.append(("\n\n".join(cur), images))
        cur = [tail] if tail else []
        images, size, fresh = [], len(tail), 0

    for block in section.blocks:
        text = _render(block, descriptions)
        if text:
            units = _split_table(block, cfg.max_chars) if block.kind == "table" and len(text) > cfg.max_chars else [text]
            for unit in units:
                if fresh and size + len(unit) > cfg.max_chars:
                    split()
                cur.append(unit)
                size += len(unit) + 2
                fresh += 1
            tail = units[-1][-cfg.overlap_chars:] if block.kind == "paragraph" and cfg.overlap_chars else ""
        if block.image is not None:
            images.append(block.image)   # keep the reference even when no description exists yet
    if fresh or images:
        parts.append(("\n\n".join(cur), images))
    return parts


def chunk_article(
    article: ParsedArticle,
    descriptions: dict[str, str] | None = None,
    cfg: ChunkConfig = ChunkConfig(),
) -> list[Chunk]:
    descriptions = descriptions or {}
    raw: list[tuple[list[str], str, list[ImageRef]]] = []   # (heading_path, text, images)
    for section in article.sections:
        path = [section.heading] if section.heading else []
        for text, imgs in _section_parts(section, descriptions, cfg):
            raw.append((path, text, imgs))

    # Merge tiny pieces into the previous chunk (or the next one when there is no previous).
    merged: list[tuple[list[str], str, list[ImageRef]]] = []
    carry: tuple[list[str], str, list[ImageRef]] | None = None
    for path, text, imgs in raw:
        if carry is not None:
            path, text, imgs = (path, carry[1] + "\n\n" + text, carry[2] + imgs)
            carry = None
        if len(text) < cfg.min_chars:
            if merged and len(merged[-1][1]) + len(text) <= cfg.max_chars:
                p, t, i = merged[-1]
                merged[-1] = (p, t + "\n\n" + (f"{path[0]}\n" if path and path != p else "") + text, i + imgs)
            else:
                carry = (path, text, imgs)
            continue
        merged.append((path, text, imgs))
    if carry is not None:
        merged.append(carry)

    return [
        Chunk(
            chunk_id=f"{article.article_id}:{i}", article_id=article.article_id, ordinal=i,
            title=article.title, url=article.url, heading_path=path, text=text,
            image_ids=[im.image_id for im in imgs], images=imgs,
        )
        for i, (path, text, imgs) in enumerate(merged)
    ]
