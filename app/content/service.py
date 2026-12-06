from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.content.models import ContentPage

SLUG_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
VALID_PAGE_STATUSES = {"draft", "published", "archived"}


def get_published_page(db: Session, *, slug: str, locale: str) -> ContentPage | None:
    return db.scalar(
        select(ContentPage).where(
            ContentPage.slug == slug,
            ContentPage.locale == locale,
            ContentPage.status == "published",
        )
    )


def upsert_content_page(
    db: Session,
    *,
    slug: str,
    locale: str,
    title: str,
    eyebrow: str,
    summary: str,
    sections: list[dict[str, object]],
    seo_title: str,
    seo_description: str,
    status: str,
    is_legal: bool,
) -> ContentPage:
    clean_slug = slug.strip().lower()
    if not SLUG_PATTERN.fullmatch(clean_slug):
        raise ValueError("Page slug must use lowercase letters, numbers and hyphens")
    if locale not in {"en", "kn", "te"}:
        raise ValueError("Unsupported page language")
    if len(title.strip()) < 3:
        raise ValueError("Page title is required")
    if len(summary.strip()) < 10:
        raise ValueError("Page summary must contain at least 10 characters")
    if status not in VALID_PAGE_STATUSES:
        raise ValueError("Unsupported page status")
    cleaned_sections: list[dict[str, object]] = []
    for item in sections[:20]:
        heading = str(item.get("heading", "")).strip()[:220]
        body = str(item.get("body", "")).strip()[:5000]
        if heading and body:
            cleaned_sections.append({"heading": heading, "body": body})
    if not cleaned_sections:
        raise ValueError("Add at least one page section")
    row = db.scalar(select(ContentPage).where(ContentPage.slug == clean_slug, ContentPage.locale == locale))
    if row:
        row.version += 1
    else:
        row = ContentPage(slug=clean_slug, locale=locale)
        db.add(row)
    row.title = title.strip()[:220]
    row.eyebrow = eyebrow.strip()[:120]
    row.summary = summary.strip()[:4000]
    row.sections = cleaned_sections
    row.seo_title = (seo_title.strip() or title.strip())[:220]
    row.seo_description = (seo_description.strip() or summary.strip())[:320]
    row.status = status
    row.is_legal = is_legal
    db.flush()
    return row
