import json
import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.lab.models import LabBatch, LabReport


def create_batch(db: Session, product_id: int, batch_code: str) -> LabBatch:
    batch = LabBatch(
        product_id=product_id, batch_code=batch_code.strip(), public_token=secrets.token_urlsafe(32), status="draft"
    )
    db.add(batch)
    db.flush()
    return batch


def add_report(
    db: Session, batch: LabBatch, report_number: str, summary: str, parameters: list[dict[str, str]]
) -> LabReport:
    report = LabReport(
        batch_id=batch.id,
        report_number=report_number.strip(),
        summary=summary.strip(),
        parameters_json=json.dumps(parameters),
        is_published=False,
    )
    db.add(report)
    db.flush()
    return report


def publish_report(db: Session, report: LabReport, *, actor_id: int | None = None) -> None:
    if report.is_superseded:
        raise ValueError("Superseded reports cannot be published")
    now = datetime.now(UTC)
    report.is_published = True
    report.published_at = now
    report.approved_at = now
    report.approved_by = actor_id
    report.batch.status = "published"


def public_batch(db: Session, token: str) -> LabBatch | None:
    return db.scalar(
        select(LabBatch)
        .options(selectinload(LabBatch.reports))
        .where(LabBatch.public_token == token, LabBatch.status == "published")
    )
