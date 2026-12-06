from __future__ import annotations

import hashlib
import re
import secrets
from pathlib import Path

DANGEROUS_PDF_MARKERS = (
    b"/JavaScript",
    b"/JS",
    b"/Launch",
    b"/EmbeddedFile",
    b"/OpenAction",
    b"/RichMedia",
)


def store_private_pdf(
    content: bytes,
    *,
    media_dir: Path,
    original_filename: str,
    max_bytes: int,
) -> tuple[str, str, int, str]:
    if not content or len(content) > max_bytes:
        raise ValueError("PDF is empty or exceeds the configured upload limit")
    if not content.startswith(b"%PDF-"):
        raise ValueError("Laboratory report must be a valid PDF file")
    if any(marker.lower() in content.lower() for marker in DANGEROUS_PDF_MARKERS):
        raise ValueError("PDF contains active or embedded content that is not allowed")
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(original_filename).stem).strip("-.")[:80] or "report"
    filename = f"{safe_stem}-{secrets.token_hex(8)}.pdf"
    relative = Path("private") / "lab" / filename
    target = media_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    checksum = hashlib.sha256(content).hexdigest()
    return relative.as_posix(), checksum, len(content), filename


def resolve_private_file(media_dir: Path, storage_key: str) -> Path:
    root = media_dir.resolve()
    target = (media_dir / storage_key).resolve()
    if root not in target.parents or not target.is_file():
        raise FileNotFoundError("Private report file was not found")
    return target
