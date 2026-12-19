"""Ghi nhật ký kiểm toán quản trị và tổng hợp luồng hoạt động gần đây."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from sqlalchemy import desc, or_
from sqlalchemy.orm import Session, aliased

from app.modules.auth.models import AdminAuditLog, DeviceOwnershipLog, User
from app.modules.telemetry.session_models import MeasurementSession

USER_SELF_AUTH_ACTIONS = frozenset(
    {
        "USER_REGISTERED",
        "USER_VERIFIED_OTP",
        "USER_GOOGLE_LOGIN",
        "USER_PASSWORD_RESET",
        "USER_SELF_DELETED_ACCOUNT",
    }
)

_OWNERSHIP_ACTION_LABELS = {
    "CLAIMED": "Gắn quyền sở hữu thiết bị",
    "UNBOUND": "Gỡ gắn thiết bị",
    "FORCE_UNBOUND": "Gỡ chủ cưỡng chế thiết bị",
}


def _classify_audit_category(log: AdminAuditLog) -> str:
    if log.target_type == "DEVICE":
        return "devices"
    if log.target_type == "USER" and log.action in USER_SELF_AUTH_ACTIONS:
        return "users"
    return "admin"


def _sort_timestamp(value: Optional[datetime]) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).timestamp()
    return value.timestamp()


def _serialize_audit_item(
    log: AdminAuditLog,
    actor_email: Optional[str],
    actor_name: Optional[str],
) -> Dict[str, Any]:
    return {
        "id": f"audit:{log.id}",
        "source": "audit",
        "category": _classify_audit_category(log),
        "action": log.action,
        "summary": log.summary,
        "reason": log.reason,
        "actor_user_id": log.actor_user_id,
        "actor_email": actor_email,
        "actor_name": actor_name,
        "target_type": log.target_type,
        "target_id": log.target_id,
        "target_user_id": log.target_user_id,
        "metadata": dict(log.metadata_json) if log.metadata_json is not None else {},
        "created_at": log.created_at,
    }


def _serialize_ownership_item(
    log: DeviceOwnershipLog,
    actor_email: Optional[str],
    actor_name: Optional[str],
    target_email: Optional[str],
) -> Dict[str, Any]:
    prefix = _OWNERSHIP_ACTION_LABELS.get(log.action, log.action)
    if target_email:
        connector = "cho" if log.action == "CLAIMED" else "khỏi"
        summary = f"{prefix} {log.device_id} {connector} {target_email}"
    else:
        summary = f"{prefix} {log.device_id}"

    metadata: Dict[str, Any] = {"device_id": log.device_id}
    if target_email:
        metadata["user_email"] = target_email

    return {
        "id": f"ownership:{log.id}",
        "source": "ownership",
        "category": "devices",
        "action": log.action,
        "summary": summary,
        "reason": log.note,
        "actor_user_id": log.performed_by_user_id,
        "actor_email": actor_email,
        "actor_name": actor_name,
        "target_type": "DEVICE",
        "target_id": log.device_id,
        "target_user_id": log.user_id,
        "metadata": metadata,
        "created_at": log.created_at,
    }


def _serialize_session_item(
    sess: MeasurementSession,
    owner_email: Optional[str],
    owner_name: Optional[str],
) -> Dict[str, Any]:
    return {
        "id": f"session:{sess.id}",
        "source": "session",
        "category": "devices",
        "action": "MEASUREMENT_SESSION",
        "summary": f"Phiên đo '{sess.session_name}' trên {sess.device_id}",
        "reason": sess.notes,
        "actor_user_id": sess.owner_user_id,
        "actor_email": owner_email,
        "actor_name": owner_name,
        "target_type": "DEVICE",
        "target_id": sess.device_id,
        "target_user_id": sess.owner_user_id,
        "metadata": {
            "session_id": sess.id,
            "environment_type": sess.environment_type,
            "is_active": bool(sess.is_active),
            "ended_at": sess.ended_at.isoformat() if sess.ended_at else None,
        },
        "created_at": sess.started_at,
    }


def record_audit_log(
    db: Session,
    *,
    actor_user_id: Optional[int],
    target_type: Literal["USER", "DEVICE", "SYSTEM"],
    target_id: str,
    action: str,
    summary: str,
    target_user_id: Optional[int] = None,
    reason: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> AdminAuditLog:
    """Thêm bản ghi kiểm toán vào transaction hiện tại (chỉ flush, không commit)."""
    cleaned_reason = reason.strip() if reason and reason.strip() else None
    entry = AdminAuditLog(
        actor_user_id=actor_user_id,
        target_type=target_type,
        target_id=str(target_id).strip()[:100],
        target_user_id=target_user_id,
        action=action.strip().upper()[:50],
        summary=summary.strip()[:255],
        reason=cleaned_reason,
        metadata_json=dict(metadata) if metadata is not None else None,
    )
    db.add(entry)
    db.flush()
    return entry


def list_recent_activity(
    db: Session,
    *,
    category: str = "all",
    limit: int = 30,
) -> List[Dict[str, Any]]:
    """Tổng hợp hoạt động gần đây từ admin_audit_logs và device_ownership_logs, mới nhất trước."""
    cat = (category or "all").strip().lower()
    if cat not in {"all", "users", "devices", "admin"}:
        cat = "all"
    safe_limit = max(1, min(int(limit), 100))

    ActorUser = aliased(User)
    audit_query = (
        db.query(
            AdminAuditLog,
            ActorUser.email.label("actor_email"),
            ActorUser.full_name.label("actor_name"),
        )
        .outerjoin(ActorUser, AdminAuditLog.actor_user_id == ActorUser.id)
    )
    if cat == "users":
        audit_query = audit_query.filter(AdminAuditLog.target_type == "USER")
    elif cat == "devices":
        audit_query = audit_query.filter(AdminAuditLog.target_type == "DEVICE")
    elif cat == "admin":
        audit_query = audit_query.filter(AdminAuditLog.action.notin_(USER_SELF_AUTH_ACTIONS))

    audit_rows = (
        audit_query.order_by(desc(AdminAuditLog.created_at), desc(AdminAuditLog.id))
        .limit(safe_limit)
        .all()
    )
    items: List[Dict[str, Any]] = [
        _serialize_audit_item(log, actor_email, actor_name)
        for log, actor_email, actor_name in audit_rows
    ]

    if cat in {"all", "devices"}:
        OwnActor = aliased(User)
        OwnTarget = aliased(User)
        ownership_rows = (
            db.query(
                DeviceOwnershipLog,
                OwnActor.email.label("actor_email"),
                OwnActor.full_name.label("actor_name"),
                OwnTarget.email.label("target_email"),
            )
            .outerjoin(OwnActor, DeviceOwnershipLog.performed_by_user_id == OwnActor.id)
            .outerjoin(OwnTarget, DeviceOwnershipLog.user_id == OwnTarget.id)
            .order_by(desc(DeviceOwnershipLog.created_at), desc(DeviceOwnershipLog.id))
            .limit(safe_limit)
            .all()
        )
        items.extend(
            _serialize_ownership_item(log, actor_email, actor_name, target_email)
            for log, actor_email, actor_name, target_email in ownership_rows
        )

    items.sort(key=lambda item: (_sort_timestamp(item["created_at"]), item["id"]), reverse=True)
    return items[:safe_limit]


def list_user_activity_history(
    db: Session,
    *,
    user_id: int,
    limit: int = 40,
) -> List[Dict[str, Any]]:
    """Tổng hợp lịch sử hoạt động của một user từ audit logs, device ownership logs và measurement sessions."""
    safe_limit = max(1, min(int(limit), 100))

    AuditActor = aliased(User)
    audit_rows = (
        db.query(
            AdminAuditLog,
            AuditActor.email.label("actor_email"),
            AuditActor.full_name.label("actor_name"),
        )
        .outerjoin(AuditActor, AdminAuditLog.actor_user_id == AuditActor.id)
        .filter(
            or_(
                AdminAuditLog.target_user_id == user_id,
                AdminAuditLog.actor_user_id == user_id,
            )
        )
        .order_by(desc(AdminAuditLog.created_at), desc(AdminAuditLog.id))
        .limit(safe_limit)
        .all()
    )
    items: List[Dict[str, Any]] = [
        _serialize_audit_item(log, actor_email, actor_name)
        for log, actor_email, actor_name in audit_rows
    ]

    OwnActor = aliased(User)
    OwnTarget = aliased(User)
    ownership_rows = (
        db.query(
            DeviceOwnershipLog,
            OwnActor.email.label("actor_email"),
            OwnActor.full_name.label("actor_name"),
            OwnTarget.email.label("target_email"),
        )
        .outerjoin(OwnActor, DeviceOwnershipLog.performed_by_user_id == OwnActor.id)
        .outerjoin(OwnTarget, DeviceOwnershipLog.user_id == OwnTarget.id)
        .filter(DeviceOwnershipLog.user_id == user_id)
        .order_by(desc(DeviceOwnershipLog.created_at), desc(DeviceOwnershipLog.id))
        .limit(safe_limit)
        .all()
    )
    items.extend(
        _serialize_ownership_item(log, actor_email, actor_name, target_email)
        for log, actor_email, actor_name, target_email in ownership_rows
    )

    SessionOwner = aliased(User)
    session_rows = (
        db.query(
            MeasurementSession,
            SessionOwner.email.label("owner_email"),
            SessionOwner.full_name.label("owner_name"),
        )
        .outerjoin(SessionOwner, MeasurementSession.owner_user_id == SessionOwner.id)
        .filter(MeasurementSession.owner_user_id == user_id)
        .order_by(desc(MeasurementSession.started_at), desc(MeasurementSession.id))
        .limit(safe_limit)
        .all()
    )
    items.extend(
        _serialize_session_item(sess, owner_email, owner_name)
        for sess, owner_email, owner_name in session_rows
    )

    items.sort(key=lambda item: (_sort_timestamp(item["created_at"]), item["id"]), reverse=True)
    return items[:safe_limit]
