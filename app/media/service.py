from __future__ import annotations

import io
import ipaddress
import secrets
import socket
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, ImageSequence, UnidentifiedImageError

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
BLOCKED_HOSTS = {"localhost", "localhost.localdomain"}
MAX_ANIMATION_FRAMES = 120
MAX_ANIMATION_SOURCE_PIXELS = 100_000_000


def _validate_public_https_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Remote image imports require a complete HTTPS URL")
    if parsed.username or parsed.password:
        raise ValueError("Remote image URL must not contain credentials")
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in BLOCKED_HOSTS:
        raise ValueError("Remote image host is not public")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(hostname, parsed.port or 443)}
    except socket.gaierror as exc:
        raise ValueError("Remote image host could not be resolved") from exc
    if not addresses:
        raise ValueError("Remote image host did not resolve")
    for raw in addresses:
        address = ipaddress.ip_address(raw)
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValueError("Remote image host resolves to a blocked network")
    return parsed.geturl()


def _decode_and_store_image(
    content: bytes,
    *,
    media_dir: Path,
    subdirectory: str,
    filename_prefix: str,
) -> str:
    try:
        image = Image.open(io.BytesIO(content))
        image.verify()
        image = Image.open(io.BytesIO(content))
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("File is not a supported image (use JPEG, PNG or WEBP)") from exc
    if image.width < 200 or image.height < 200:
        raise ValueError("Image must be at least 200 × 200 pixels")
    if image.width * image.height > 25_000_000:
        raise ValueError("Image dimensions exceed the safety limit")
    target_dir = media_dir / "public" / subdirectory
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{filename_prefix}-{secrets.token_hex(8)}.webp"
    target = target_dir / filename
    frame_count = int(getattr(image, "n_frames", 1))
    if frame_count > MAX_ANIMATION_FRAMES:
        raise ValueError(f"Animated image cannot exceed {MAX_ANIMATION_FRAMES} frames")
    if image.width * image.height * frame_count > MAX_ANIMATION_SOURCE_PIXELS:
        raise ValueError("Animated image requires too much processing")
    if frame_count > 1:
        frames: list[Image.Image] = []
        durations: list[int] = []
        for frame in ImageSequence.Iterator(image):
            converted = frame.convert("RGBA")
            converted.thumbnail((1800, 1800))
            frames.append(converted.copy())
            durations.append(min(max(int(frame.info.get("duration", image.info.get("duration", 100))), 20), 10_000))
        frames[0].save(
            target,
            "WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=int(image.info.get("loop", 0)),
            quality=82,
            method=6,
        )
    else:
        image.thumbnail((1800, 1800))
        image.convert("RGB").save(target, "WEBP", quality=84, method=6)
    return f"/media/{subdirectory}/{filename}"


def import_remote_image(
    url: str,
    *,
    media_dir: Path,
    max_bytes: int,
    filename_prefix: str,
    transport: httpx.BaseTransport | None = None,
) -> str:
    current = _validate_public_https_url(url)
    with httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(12.0, connect=5.0),
        follow_redirects=False,
        headers={"User-Agent": "OrganicCommerceMediaImporter/1.0"},
    ) as client:
        for _ in range(4):
            with client.stream("GET", current) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("Remote image redirect did not include a location")
                    current = _validate_public_https_url(urljoin(current, location))
                    continue
                if response.status_code != 200:
                    raise ValueError(f"Remote image returned HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if content_type not in ALLOWED_IMAGE_TYPES:
                    raise ValueError("Remote URL did not return an allowed image type")
                declared = response.headers.get("content-length")
                if declared and int(declared) > max_bytes:
                    raise ValueError("Remote image exceeds the configured size limit")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise ValueError("Remote image exceeds the configured size limit")
                return _decode_and_store_image(
                    bytes(data),
                    media_dir=media_dir,
                    subdirectory="products",
                    filename_prefix=filename_prefix,
                )
        raise ValueError("Remote image redirected too many times")


def store_product_image_upload(
    content: bytes,
    *,
    media_dir: Path,
    filename_prefix: str,
) -> str:
    """Validate, downsize and store an admin-uploaded product photo as WEBP.

    Shared by the product-create and thumbnail-replace admin actions so both
    paths apply the same size/dimension checks and produce the same on-disk format.
    """
    return _decode_and_store_image(
        content,
        media_dir=media_dir,
        subdirectory="products",
        filename_prefix=filename_prefix,
    )


def resolve_product_image(
    value: str,
    *,
    media_dir: Path,
    max_bytes: int,
    filename_prefix: str,
) -> str:
    clean = value.strip()
    if not clean:
        return ""
    if clean.startswith(("/media/", "/static/")):
        return clean[:1000]
    return import_remote_image(
        clean,
        media_dir=media_dir,
        max_bytes=max_bytes,
        filename_prefix=filename_prefix,
    )
