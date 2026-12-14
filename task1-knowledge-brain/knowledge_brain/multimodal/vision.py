"""Screenshot discovery, local caching, and vision-model description extraction."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..ingestion.models import ImageRef, ParsedArticle
from ..llm import LLMClient, extract_json_object

_SCHEMA = """
CREATE TABLE IF NOT EXISTS image_descriptions (
    article_id       TEXT NOT NULL,
    image_id         TEXT NOT NULL,
    url              TEXT NOT NULL,
    local_path       TEXT,
    mime_type        TEXT,
    summary          TEXT NOT NULL,
    ui_elements_json TEXT NOT NULL DEFAULT '[]',
    steps_shown_json TEXT NOT NULL DEFAULT '[]',
    uncertain        INTEGER NOT NULL DEFAULT 0,
    uncertainty_note TEXT NOT NULL DEFAULT '',
    model            TEXT NOT NULL DEFAULT '',
    active           INTEGER NOT NULL DEFAULT 1,
    described_at     TEXT NOT NULL,
    PRIMARY KEY (article_id, image_id)
);
CREATE INDEX IF NOT EXISTS idx_img_active ON image_descriptions(active, image_id);
"""

_SYSTEM_PROMPT = (
    "You inspect help-center product screenshots for a software knowledge base. "
    "Extract ONLY what is clearly visible in the screenshot: menu paths, settings names, "
    "buttons, tabs, fields, and error messages. Do NOT invent labels or guess hidden text. "
    "If the image is blurry, cropped, or unreadable, set uncertain=true and explain in uncertainty_note. "
    "Return valid JSON with keys: summary (string), ui_elements (list of strings), "
    "steps_shown (list of strings), uncertain (boolean), uncertainty_note (string)."
)

MAX_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


@dataclass
class ImageDescriptionRecord:
    article_id: str
    image_id: str
    url: str
    local_path: str | None
    mime_type: str | None
    summary: str
    ui_elements: list[str]
    steps_shown: list[str]
    uncertain: bool
    uncertainty_note: str
    model: str

    def to_searchable_text(self) -> str:
        parts = [self.summary]
        if self.ui_elements:
            parts.append("UI elements: " + ", ".join(self.ui_elements))
        if self.steps_shown:
            parts.append("Steps visible: " + "; ".join(self.steps_shown))
        if self.uncertain and self.uncertainty_note:
            parts.append(f"(Uncertain: {self.uncertainty_note})")
        return " | ".join(p for p in parts if p)


def _guess_mime(url: str, header_ct: str | None) -> str:
    if header_ct:
        base = header_ct.split(";")[0].strip().lower()
        if base in ALLOWED_MIMES:
            return base
    ext = Path(urlsplit(url).path).suffix.lower()
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    return "image/png"


def _ext_for_mime(mime: str) -> str:
    return {
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }.get(mime, ".png")


class VisionStore:
    """Downloads, describes, and persists article screenshots in SQLite + local disk cache."""

    def __init__(self, conn: sqlite3.Connection, images_dir: str | Path = "data/images"):
        self._db = conn
        self._images_dir = Path(images_dir)
        self._db.executescript(_SCHEMA)

    def get_descriptions_for_article(self, article_id: str) -> dict[str, str]:
        rows = self._db.execute(
            "SELECT * FROM image_descriptions WHERE article_id=? AND active=1",
            (article_id,),
        ).fetchall()
        out: dict[str, str] = {}
        for r in rows:
            rec = self._row_to_record(r)
            out[rec.image_id] = rec.to_searchable_text()
        return out

    def get_image_records(self, image_ids: list[str]) -> list[ImageDescriptionRecord]:
        if not image_ids:
            return []
        placeholders = ",".join("?" for _ in image_ids)
        rows = self._db.execute(
            f"SELECT * FROM image_descriptions WHERE active=1 AND image_id IN ({placeholders})",
            tuple(image_ids),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_image_file(self, image_id: str) -> tuple[Path, str] | None:
        row = self._db.execute(
            "SELECT local_path, mime_type FROM image_descriptions WHERE image_id=? AND active=1 LIMIT 1",
            (image_id,),
        ).fetchone()
        if not row or not row["local_path"]:
            return None
        p = Path(row["local_path"])
        if not p.is_file():
            return None
        return p, row["mime_type"] or "image/png"

    def deactivate_article_images(self, article_id: str) -> None:
        self._db.execute("UPDATE image_descriptions SET active=0 WHERE article_id=?", (article_id,))

    def upsert_description(self, rec: ImageDescriptionRecord) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._db.execute(
            "INSERT INTO image_descriptions("
            "article_id, image_id, url, local_path, mime_type, summary, ui_elements_json, "
            "steps_shown_json, uncertain, uncertainty_note, model, active, described_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)"
            " ON CONFLICT(article_id, image_id) DO UPDATE SET url=excluded.url, "
            " local_path=excluded.local_path, mime_type=excluded.mime_type, summary=excluded.summary, "
            " ui_elements_json=excluded.ui_elements_json, steps_shown_json=excluded.steps_shown_json, "
            " uncertain=excluded.uncertain, uncertainty_note=excluded.uncertainty_note, "
            " model=excluded.model, active=1, described_at=excluded.described_at",
            (
                rec.article_id,
                rec.image_id,
                rec.url,
                rec.local_path,
                rec.mime_type,
                rec.summary,
                json.dumps(rec.ui_elements, ensure_ascii=False),
                json.dumps(rec.steps_shown, ensure_ascii=False),
                1 if rec.uncertain else 0,
                rec.uncertainty_note,
                rec.model,
                now,
            ),
        )

    async def process_article_images(
        self,
        article: ParsedArticle,
        llm: LLMClient,
        *,
        http_client: httpx.AsyncClient | None = None,
        user_agent: str = "BusinessLabsCapstoneBot/0.1",
        force: bool = False,
    ) -> dict[str, str]:
        """Download & describe any new/undescribed screenshots for ``article``."""
        existing = {} if force else self.get_descriptions_for_article(article.article_id)
        images = article.images
        if not images:
            return {}

        self._images_dir.mkdir(parents=True, exist_ok=True)
        own_client = http_client is None
        client = http_client or httpx.AsyncClient(headers={"User-Agent": user_agent})
        try:
            for sec in article.sections:
                for blk in sec.blocks:
                    if blk.image is None:
                        continue
                    img = blk.image
                    if img.image_id in existing:
                        continue
                    rec = await self._describe_one(
                        article=article,
                        section_heading=sec.heading or "(intro)",
                        img=img,
                        llm=llm,
                        client=client,
                    )
                    self.upsert_description(rec)
                    existing[img.image_id] = rec.to_searchable_text()
            return existing
        finally:
            if own_client:
                await client.aclose()

    async def _describe_one(
        self,
        *,
        article: ParsedArticle,
        section_heading: str,
        img: ImageRef,
        llm: LLMClient,
        client: httpx.AsyncClient,
    ) -> ImageDescriptionRecord:
        image_bytes, mime, local_path = await self._download_image(img, client)
        if image_bytes is None:
            fallback_summary = (
                f"Screenshot referenced near: {img.context_before or section_heading}"
                if (img.context_before or section_heading)
                else "Screenshot could not be downloaded."
            )
            return ImageDescriptionRecord(
                article_id=article.article_id,
                image_id=img.image_id,
                url=img.url,
                local_path=None,
                mime_type=None,
                summary=fallback_summary,
                ui_elements=[],
                steps_shown=[],
                uncertain=True,
                uncertainty_note="Image download failed or exceeded size limit; relying on surrounding text.",
                model="none",
            )

        user_prompt = (
            f"Article title: {article.title}\n"
            f"Section: {section_heading}\n"
            f"Text before screenshot: {img.context_before}\n"
            f"Text after screenshot: {img.context_after}\n"
            f"Image alt text: {img.alt or '(none)'}\n\n"
            "Describe the screenshot accurately in JSON."
        )
        try:
            resp = await llm.complete(
                system=_SYSTEM_PROMPT,
                user=user_prompt,
                tier="fast",
                max_tokens=500,
                temperature=0.0,
                image_bytes=image_bytes,
                image_mime=mime,
                json_mode=True,
            )
            data = extract_json_object(resp.text)
            return ImageDescriptionRecord(
                article_id=article.article_id,
                image_id=img.image_id,
                url=img.url,
                local_path=str(local_path) if local_path else None,
                mime_type=mime,
                summary=str(data.get("summary") or "Screenshot of product interface."),
                ui_elements=[str(x) for x in data.get("ui_elements", []) if x],
                steps_shown=[str(x) for x in data.get("steps_shown", []) if x],
                uncertain=bool(data.get("uncertain", False)),
                uncertainty_note=str(data.get("uncertainty_note") or ""),
                model=f"{resp.provider}:{resp.model}",
            )
        except Exception as exc:
            return ImageDescriptionRecord(
                article_id=article.article_id,
                image_id=img.image_id,
                url=img.url,
                local_path=str(local_path) if local_path else None,
                mime_type=mime,
                summary=f"Screenshot near: {img.context_before or section_heading}",
                ui_elements=[],
                steps_shown=[],
                uncertain=True,
                uncertainty_note=f"Vision analysis unavailable ({type(exc).__name__}).",
                model="fallback",
            )

    async def _download_image(
        self, img: ImageRef, client: httpx.AsyncClient
    ) -> tuple[bytes | None, str, Path | None]:
        for ext in (".png", ".jpg", ".webp", ".gif"):
            cached = self._images_dir / f"{img.image_id}{ext}"
            if cached.is_file():
                mime = _guess_mime(cached.name, None)
                return cached.read_bytes(), mime, cached
        try:
            resp = await client.get(img.url, timeout=15.0, follow_redirects=True)
            if resp.status_code != 200:
                return None, "image/png", None
            content = resp.content
            if not content or len(content) > MAX_IMAGE_BYTES:
                return None, "image/png", None
            mime = _guess_mime(img.url, resp.headers.get("content-type"))
            out_path = self._images_dir / f"{img.image_id}{_ext_for_mime(mime)}"
            out_path.write_bytes(content)
            return content, mime, out_path
        except httpx.HTTPError:
            return None, "image/png", None

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ImageDescriptionRecord:
        return ImageDescriptionRecord(
            article_id=row["article_id"],
            image_id=row["image_id"],
            url=row["url"],
            local_path=row["local_path"],
            mime_type=row["mime_type"],
            summary=row["summary"],
            ui_elements=json.loads(row["ui_elements_json"] or "[]"),
            steps_shown=json.loads(row["steps_shown_json"] or "[]"),
            uncertain=bool(row["uncertain"]),
            uncertainty_note=row["uncertainty_note"] or "",
            model=row["model"] or "",
        )
