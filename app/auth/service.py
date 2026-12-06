from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import AdminLoginAttempt, AdminUser, AuditLog
from app.core.security import verify_password

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "super_admin": {"*"},
    "business_owner": {"*"},
    "catalog_manager": {
        "dashboard.read",
        "catalog.read",
        "catalog.write",
        "inventory.read",
        "content.read",
        "content.write",
    },
    "order_manager": {
        "dashboard.read",
        "shipping.read",
        "orders.read",
        "orders.write",
        "payments.verify",
        "inventory.read",
    },
    "inventory_manager": {
        "dashboard.read",
        "inventory.read",
        "inventory.write",
        "catalog.read",
        "shipping.read",
        "shipping.write",
    },
    "lab_manager": {"dashboard.read", "lab.read", "lab.write", "lab.publish", "catalog.read"},
    "wholesale_manager": {
        "dashboard.read",
        "wholesale.read",
        "wholesale.write",
        "orders.read",
    },
    "support_agent": {
        "dashboard.read",
        "enquiries.read",
        "enquiries.write",
        "orders.read",
        "notifications.read",
        "notifications.write",
    },
    "auditor": {
        "dashboard.read",
        "catalog.read",
        "orders.read",
        "inventory.read",
        "lab.read",
        "wholesale.read",
        "enquiries.read",
        "audit.read",
        "content.read",
        "shipping.read",
        "notifications.read",
    },
}


def has_permission(user: AdminUser, permission: str) -> bool:
    permissions = ROLE_PERMISSIONS.get(user.role, set())
    return "*" in permissions or permission in permissions


def login_is_rate_limited(db: Session, *, email: str, ip_address: str) -> bool:
    window_start = datetime.now(UTC) - timedelta(minutes=15)
    failures = db.scalar(
        select(func.count(AdminLoginAttempt.id)).where(
            AdminLoginAttempt.succeeded.is_(False),
            AdminLoginAttempt.created_at >= window_start,
            (AdminLoginAttempt.email == email.lower().strip()) | (AdminLoginAttempt.ip_address == ip_address),
        )
    )
    return bool(failures and failures >= 8)


def record_login_attempt(db: Session, *, email: str, ip_address: str, succeeded: bool) -> None:
    db.add(
        AdminLoginAttempt(
            email=email.lower().strip()[:320],
            ip_address=ip_address[:64],
            succeeded=succeeded,
        )
    )


def authenticate(db: Session, email: str, password: str) -> AdminUser | None:
    user = db.scalar(select(AdminUser).where(AdminUser.email == email.lower().strip()))
    if not user or not user.is_active or not verify_password(user.password_hash, password):
        return None
    return user


def require_admin(request: Request, db: Session) -> AdminUser:
    user_id = request.session.get("admin_user_id")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        parsed_id = int(user_id)
    except (TypeError, ValueError):
        request.session.clear()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required") from None
    user = db.get(AdminUser, parsed_id)
    if not user or not user.is_active:
        request.session.clear()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    return user


def require_permission(request: Request, db: Session, permission: str) -> AdminUser:
    user = require_admin(request, db)
    if not has_permission(user, permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied")
    return user


def audit(
    db: Session,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: str,
    details: str = "",
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action[:120],
            entity_type=entity_type[:80],
            entity_id=entity_id[:80],
            details=details[:2000],
        )
    )
