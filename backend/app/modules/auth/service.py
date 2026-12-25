from datetime import datetime, timedelta, timezone
import math
from typing import Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    generate_otp_code,
    hash_otp_code,
    hash_password,
    mask_email,
    mask_phone,
    normalize_vn_phone,
    verify_otp_code,
    verify_password,
)
from app.modules.admin.audit import record_audit_log
from app.modules.auth import firebase_auth, google_oauth, notifier
from app.modules.auth.dependencies import ensure_user_active_or_auto_unlock
from app.modules.auth.models import AuthOtpCode, User
from app.modules.auth.schemas import (
    AuthConfigResponse,
    AuthTokenResponse,
    ChangePasswordRequest,
    FirebaseMobileConfigResponse,
    FirebaseWebConfigResponse,
    ForgotPasswordRequest,
    GoogleLoginRequest,
    OtpChallengeResponse,
    ProfileUpdateRequest,
    ResendOtpRequest,
    ResetPasswordFirebaseRequest,
    ResetPasswordRequest,
    UpdatePreferencesRequest,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
    VerifyOtpRequest,
    VerifyPhoneFirebaseRequest,
)

_FIREBASE_SMS_ENDPOINT_DETAIL = (
    "Xác thực SMS sử dụng Firebase Phone Auth. "
    "Vui lòng dùng endpoint /verify-phone-firebase hoặc /reset-password-firebase."
)


def get_auth_config() -> AuthConfigResponse:
    """Trả về khả năng xác thực đang bật (Email OTP, Firebase Phone SMS, Google OAuth) mà không lộ bí mật."""
    web_cfg = settings.firebase_web_config
    mobile_cfg = settings.firebase_mobile_config
    return AuthConfigResponse(
        email_enabled=settings.email_otp_enabled,
        sms_enabled=settings.sms_otp_enabled,
        sms_provider="firebase",
        google_enabled=settings.google_oauth_enabled,
        google_web_client_id=settings.GOOGLE_WEB_CLIENT_ID or None,
        otp_expire_seconds=settings.OTP_EXPIRE_SECONDS,
        firebase_web_config=FirebaseWebConfigResponse(**web_cfg) if web_cfg else None,
        firebase_mobile_config=FirebaseMobileConfigResponse(**mobile_cfg) if mobile_cfg else None,
    )


def _ensure_channel_enabled(channel: Literal["email", "sms"]) -> None:
    if channel == "email" and not settings.email_otp_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ xác thực qua Email hiện chưa được kích hoạt.",
        )
    if channel == "sms" and not settings.sms_otp_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ xác thực qua SMS hiện chưa được kích hoạt.",
        )


def _mask_destination(channel: Literal["email", "sms"], destination: str) -> str:
    return mask_email(destination) if channel == "email" else mask_phone(destination)


def _build_otp_challenge_response(
    channel: Literal["email", "sms"],
    destination: str,
    message: str,
) -> OtpChallengeResponse:
    provider = "firebase" if channel == "sms" else "email_smtp"
    phone_e164 = f"+{destination}" if channel == "sms" else None
    return OtpChallengeResponse(
        requires_verification=True,
        channel=channel,
        provider=provider,
        phone_e164=phone_e164,
        masked_destination=_mask_destination(channel, destination),
        expires_in_seconds=settings.OTP_EXPIRE_SECONDS,
        resend_after_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
        message=message,
    )


def _reject_legacy_sms_endpoint(channel: Literal["email", "sms"]) -> None:
    if channel == "sms":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_FIREBASE_SMS_ENDPOINT_DETAIL,
        )


def _find_user_by_identifier(db: Session, identifier: str) -> Optional[User]:
    cleaned = (identifier or "").strip()
    if not cleaned:
        return None
    if "@" in cleaned:
        return db.query(User).filter(func.lower(User.email) == cleaned.lower()).first()
    try:
        normalized_phone = normalize_vn_phone(cleaned)
    except ValueError:
        return None
    return db.query(User).filter(User.phone == normalized_phone).first()


def _resolve_channel_destination(user: User, channel: Literal["email", "sms"]) -> Optional[str]:
    if channel == "email":
        return user.email.strip().lower() if user.email else None
    return user.phone if user.phone else None


def create_and_send_otp(
    db: Session,
    user: User,
    purpose: Literal["REGISTER", "RESET_PASSWORD", "DELETE_ACCOUNT"],
    channel: Literal["email", "sms"],
    destination: str,
) -> AuthOtpCode:
    """Sinh mã OTP 6 số, kiểm tra cooldown/giới hạn giờ, lưu hash vào DB và gửi qua notifier."""
    now = datetime.now(timezone.utc)

    latest = (
        db.query(AuthOtpCode)
        .filter(
            or_(
                AuthOtpCode.destination == destination,
                AuthOtpCode.user_id == user.id,
            ),
            AuthOtpCode.purpose == purpose,
        )
        .order_by(AuthOtpCode.created_at.desc(), AuthOtpCode.id.desc())
        .first()
    )
    if latest is not None:
        elapsed = (now - latest.created_at).total_seconds()
        if elapsed < settings.OTP_RESEND_COOLDOWN_SECONDS:
            remaining = max(1, math.ceil(settings.OTP_RESEND_COOLDOWN_SECONDS - elapsed))
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Vui lòng đợi {remaining} giây trước khi yêu cầu gửi lại mã OTP.",
                headers={"Retry-After": str(remaining)},
            )

    one_hour_ago = now - timedelta(seconds=3600)
    hourly_count = (
        db.query(func.count(AuthOtpCode.id))
        .filter(
            AuthOtpCode.destination == destination,
            AuthOtpCode.created_at >= one_hour_ago,
        )
        .scalar()
        or 0
    )
    if hourly_count >= settings.OTP_MAX_SENDS_PER_HOUR:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Bạn đã vượt quá giới hạn số lần gửi mã OTP trong 1 giờ. Vui lòng thử lại sau.",
        )

    db.query(AuthOtpCode).filter(
        AuthOtpCode.user_id == user.id,
        AuthOtpCode.purpose == purpose,
        AuthOtpCode.consumed_at.is_(None),
    ).update({"consumed_at": now}, synchronize_session=False)

    code = generate_otp_code()
    otp_row = AuthOtpCode(
        user_id=user.id,
        purpose=purpose,
        channel=channel,
        destination=destination,
        code_hash=hash_otp_code(purpose, destination, code),
        attempts=0,
        max_attempts=settings.OTP_MAX_ATTEMPTS,
        expires_at=now + timedelta(seconds=settings.OTP_EXPIRE_SECONDS),
        consumed_at=None,
        created_at=now,
    )
    db.add(otp_row)
    db.flush()
    db.commit()

    try:
        notifier.dispatch_otp(channel, destination, code, purpose)
    except RuntimeError:
        otp_row.consumed_at = datetime.now(timezone.utc)
        db.add(otp_row)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Không thể gửi mã OTP vào lúc này. Vui lòng thử lại sau.",
        )

    return otp_row


def verify_and_consume_otp(
    db: Session,
    user: User,
    purpose: Literal["REGISTER", "RESET_PASSWORD", "DELETE_ACCOUNT"],
    channel: Literal["email", "sms"],
    destination: str,
    code: str,
) -> AuthOtpCode:
    """Xác thực mã OTP với khóa dòng PostgreSQL và đánh dấu consumed_at ngay khi khớp."""
    now = datetime.now(timezone.utc)
    otp = (
        db.query(AuthOtpCode)
        .filter(
            AuthOtpCode.user_id == user.id,
            AuthOtpCode.purpose == purpose,
            AuthOtpCode.channel == channel,
            AuthOtpCode.destination == destination,
            AuthOtpCode.consumed_at.is_(None),
        )
        .order_by(AuthOtpCode.created_at.desc(), AuthOtpCode.id.desc())
        .with_for_update()
        .first()
    )
    if otp is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không hợp lệ hoặc đã hết hạn.",
        )

    if otp.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP đã hết hạn. Vui lòng yêu cầu gửi mã mới.",
        )

    if otp.attempts >= otp.max_attempts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP đã bị vô hiệu hóa do nhập sai quá số lần cho phép. Vui lòng yêu cầu gửi mã mới.",
        )

    if not verify_otp_code(purpose, destination, code, otp.code_hash):
        otp.attempts += 1
        if otp.attempts >= otp.max_attempts:
            otp.consumed_at = now
            db.add(otp)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mã OTP đã bị vô hiệu hóa do nhập sai quá số lần cho phép. Vui lòng yêu cầu gửi mã mới.",
            )
        db.add(otp)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không chính xác.",
        )

    otp.consumed_at = now
    db.add(otp)
    db.flush()
    return otp


def _build_auth_token_response(user: User) -> AuthTokenResponse:
    access_token = create_access_token(
        user_id=user.id,
        role=user.role,
        token_version=int(user.token_version),
    )
    refresh_token = create_refresh_token(
        user_id=user.id,
        token_version=int(user.token_version),
    )
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserProfileResponse.model_validate(user),
    )


def register_user(db: Session, payload: UserRegisterRequest) -> OtpChallengeResponse:
    """Đăng ký tài khoản USER mới (chưa xác thực) và gửi mã OTP 6 số qua Email hoặc SMS."""
    channel = payload.verification_channel
    _ensure_channel_enabled(channel)
    if channel == "sms" and not payload.phone:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Vui lòng cung cấp số điện thoại Việt Nam khi chọn xác thực qua SMS.",
        )

    normalized_email = payload.email.strip().lower()
    existing = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if existing is not None:
        if existing.email_verified or existing.phone_verified:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email này đã được đăng ký sử dụng.",
            )
        if payload.phone:
            phone_owner = (
                db.query(User)
                .filter(User.phone == payload.phone, User.id != existing.id)
                .first()
            )
            if phone_owner is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Số điện thoại này đã được đăng ký sử dụng.",
                )
        existing.full_name = payload.full_name.strip()
        existing.password_hash = hash_password(payload.password)
        existing.phone = payload.phone
        existing.preferred_otp_channel = channel
        user = existing
        db.add(user)
    else:
        if payload.phone:
            phone_owner = db.query(User).filter(User.phone == payload.phone).first()
            if phone_owner is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Số điện thoại này đã được đăng ký sử dụng.",
                )
        user = User(
            email=normalized_email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name.strip(),
            phone=payload.phone,
            role="USER",
            is_active=True,
            account_status="ACTIVE",
            email_verified=False,
            phone_verified=False,
            preferred_otp_channel=channel,
            token_version=1,
        )
        db.add(user)

    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email hoặc số điện thoại này đã được đăng ký sử dụng.",
        )

    record_audit_log(
        db,
        actor_user_id=user.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="USER_REGISTERED",
        summary=f"Đăng ký tài khoản mới {user.email}",
        metadata={"channel": channel, "provider": "firebase" if channel == "sms" else "email_smtp"},
    )

    if channel == "sms":
        assert user.phone is not None
        db.commit()
        return OtpChallengeResponse(
            requires_verification=True,
            channel="sms",
            provider="firebase",
            phone_e164=f"+{user.phone}",
            masked_destination=mask_phone(user.phone),
            expires_in_seconds=settings.OTP_EXPIRE_SECONDS,
            resend_after_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
            message="Vui lòng hoàn tất xác thực mã OTP SMS qua Firebase để kích hoạt tài khoản.",
        )

    create_and_send_otp(db, user, "REGISTER", "email", normalized_email)
    return _build_otp_challenge_response(
        channel="email",
        destination=normalized_email,
        message="Mã xác thực OTP 6 số đã được gửi. Vui lòng kiểm tra để hoàn tất đăng ký.",
    )


def verify_registration_otp(db: Session, payload: VerifyOtpRequest) -> AuthTokenResponse:
    """Xác thực mã OTP đăng ký qua Email, kích hoạt trạng thái email_verified và cấp JWT."""
    _reject_legacy_sms_endpoint(payload.channel)
    user = _find_user_by_identifier(db, payload.identifier)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không hợp lệ hoặc đã hết hạn.",
        )

    destination = _resolve_channel_destination(user, payload.channel)
    if not destination:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không hợp lệ hoặc đã hết hạn.",
        )

    verify_and_consume_otp(db, user, "REGISTER", payload.channel, destination, payload.code)
    user.email_verified = True

    db.add(user)
    record_audit_log(
        db,
        actor_user_id=user.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="USER_VERIFIED_OTP",
        summary=f"Xác thực tài khoản {user.email} qua {payload.channel.upper()}",
        metadata={"channel": payload.channel},
    )
    db.commit()
    db.refresh(user)
    return _build_auth_token_response(user)


def verify_registration_phone_firebase(
    db: Session,
    payload: VerifyPhoneFirebaseRequest,
) -> AuthTokenResponse:
    """Xác thực Firebase Phone ID Token sau đăng ký, kích hoạt phone_verified=True và cấp JWT."""
    try:
        token_info = firebase_auth.verify_firebase_phone_token(payload.firebase_id_token)
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ xác thực qua SMS hiện chưa được kích hoạt.",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token xác thực SMS Firebase không hợp lệ hoặc đã hết hạn.",
        )

    verified_phone = token_info["phone"]
    if payload.identifier:
        user = _find_user_by_identifier(db, payload.identifier)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy tài khoản tương ứng với số điện thoại này.",
            )
        if user.phone != verified_phone:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Số điện thoại xác thực không khớp với tài khoản đã đăng ký.",
            )
    else:
        user = db.query(User).filter(User.phone == verified_phone).first()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy tài khoản tương ứng với số điện thoại này.",
            )

    ensure_user_active_or_auto_unlock(db, user)

    user.phone_verified = True
    db.add(user)
    record_audit_log(
        db,
        actor_user_id=user.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="USER_VERIFIED_OTP",
        summary=f"Xác thực tài khoản {user.email} qua SMS (Firebase)",
        metadata={"channel": "sms", "provider": "firebase"},
    )
    db.commit()
    db.refresh(user)
    return _build_auth_token_response(user)


def resend_otp(db: Session, payload: ResendOtpRequest) -> OtpChallengeResponse:
    """Gửi lại mã OTP qua Email cho REGISTER hoặc RESET_PASSWORD (có giới hạn cooldown & 5 lần/giờ)."""
    _reject_legacy_sms_endpoint(payload.channel)
    _ensure_channel_enabled(payload.channel)
    user = _find_user_by_identifier(db, payload.identifier)

    if payload.purpose == "REGISTER":
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy tài khoản tương ứng.",
            )
        if user.email_verified or user.phone_verified:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tài khoản này đã được xác thực.",
            )
        destination = _resolve_channel_destination(user, payload.channel)
        if not destination:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Tài khoản chưa có địa chỉ email hợp lệ để gửi mã OTP.",
            )
        create_and_send_otp(db, user, "REGISTER", payload.channel, destination)
        return _build_otp_challenge_response(
            channel=payload.channel,
            destination=destination,
            message="Mã xác thực OTP mới đã được gửi.",
        )

    generic_msg = "Nếu thông tin khớp với tài khoản đang hoạt động, mã OTP 6 số có hiệu lực 5 phút đã được gửi."
    if user is not None and user.is_active:
        destination = _resolve_channel_destination(user, payload.channel)
        if destination:
            create_and_send_otp(db, user, "RESET_PASSWORD", payload.channel, destination)
            return _build_otp_challenge_response(
                channel=payload.channel,
                destination=destination,
                message="Mã OTP khôi phục mật khẩu mới đã được gửi.",
            )
    return _build_otp_challenge_response(
        channel=payload.channel,
        destination=payload.identifier.strip(),
        message=generic_msg,
    )


def request_password_reset(db: Session, payload: ForgotPasswordRequest) -> dict:
    """Gửi mã OTP 5 phút khôi phục mật khẩu qua Email với phản hồi đồng nhất chống dò tài khoản."""
    _reject_legacy_sms_endpoint(payload.channel)
    _ensure_channel_enabled(payload.channel)
    uniform_response = {
        "message": "Nếu thông tin khớp với tài khoản đang hoạt động, mã OTP 6 số có hiệu lực 5 phút đã được gửi.",
        "expires_in_seconds": settings.OTP_EXPIRE_SECONDS,
        "resend_after_seconds": settings.OTP_RESEND_COOLDOWN_SECONDS,
    }

    user = _find_user_by_identifier(db, payload.identifier)
    if user is None or not user.is_active:
        return uniform_response

    destination = _resolve_channel_destination(user, payload.channel)
    if not destination:
        return uniform_response

    create_and_send_otp(db, user, "RESET_PASSWORD", payload.channel, destination)
    return uniform_response


def confirm_password_reset(db: Session, payload: ResetPasswordRequest) -> dict:
    """Xác thực mã OTP Email khôi phục mật khẩu, cập nhật mật khẩu mới và thu hồi toàn bộ JWT cũ."""
    _reject_legacy_sms_endpoint(payload.channel)
    user = _find_user_by_identifier(db, payload.identifier)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không hợp lệ hoặc đã hết hạn.",
        )

    destination = _resolve_channel_destination(user, payload.channel)
    if not destination:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không hợp lệ hoặc đã hết hạn.",
        )

    verify_and_consume_otp(db, user, "RESET_PASSWORD", payload.channel, destination, payload.code)
    user.password_hash = hash_password(payload.new_password)
    user.email_verified = True
    user.token_version = int(user.token_version) + 1

    db.add(user)
    record_audit_log(
        db,
        actor_user_id=user.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="USER_PASSWORD_RESET",
        summary=f"Đặt lại mật khẩu cho {user.email}",
        metadata={"channel": payload.channel},
    )
    db.commit()
    return {"message": "Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại."}


def reset_password_with_firebase_phone(
    db: Session,
    payload: ResetPasswordFirebaseRequest,
) -> dict:
    """Đặt lại mật khẩu bằng Firebase Phone ID Token, tăng token_version và ghi audit log."""
    try:
        token_info = firebase_auth.verify_firebase_phone_token(payload.firebase_id_token)
    except RuntimeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dịch vụ xác thực qua SMS hiện chưa được kích hoạt.",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token xác thực SMS Firebase không hợp lệ hoặc đã hết hạn.",
        )

    verified_phone = token_info["phone"]
    user = db.query(User).filter(User.phone == verified_phone).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản gắn với số điện thoại này.",
        )

    ensure_user_active_or_auto_unlock(db, user)

    user.password_hash = hash_password(payload.new_password)
    user.phone_verified = True
    user.token_version = int(user.token_version or 1) + 1

    db.add(user)
    record_audit_log(
        db,
        actor_user_id=user.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="USER_PASSWORD_RESET",
        summary=f"Đặt lại mật khẩu cho {user.email} qua SMS (Firebase)",
        metadata={"channel": "sms", "provider": "firebase"},
    )
    db.commit()
    return {"message": "Đặt lại mật khẩu thành công. Vui lòng đăng nhập bằng mật khẩu mới."}


def update_user_preferences(
    db: Session,
    user: User,
    payload: UpdatePreferencesRequest,
) -> UserProfileResponse:
    """Cập nhật kênh nhận OTP/thông báo ưa thích của người dùng đang đăng nhập."""
    user.preferred_otp_channel = payload.preferred_otp_channel
    db.add(user)
    db.commit()
    db.refresh(user)
    return UserProfileResponse.model_validate(user)


def update_user_profile(
    db: Session,
    user: User,
    payload: ProfileUpdateRequest,
) -> UserProfileResponse:
    """Cập nhật họ tên hiển thị và ảnh đại diện (base64 <= 200 KB hoặc preset màu)."""
    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.clear_avatar:
        user.avatar_data = None
    elif payload.avatar_data is not None:
        user.avatar_data = payload.avatar_data
    db.add(user)
    db.commit()
    db.refresh(user)
    return UserProfileResponse.model_validate(user)


def change_user_password(
    db: Session,
    user: User,
    payload: ChangePasswordRequest,
) -> dict:
    """Đổi mật khẩu (hoặc đặt mật khẩu lần đầu cho tài khoản Google-only) và cấp lại JWT mới."""
    if user.has_password:
        if not payload.current_password or not verify_password(
            payload.current_password, user.password_hash or ""
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mật khẩu hiện tại không chính xác.",
            )
        if verify_password(payload.new_password, user.password_hash or ""):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mật khẩu mới phải khác mật khẩu hiện tại.",
            )

    user.password_hash = hash_password(payload.new_password)
    user.token_version = (user.token_version or 1) + 1
    db.add(user)
    db.commit()
    db.refresh(user)

    token_bundle = _build_auth_token_response(user)
    result = token_bundle.model_dump()
    result["message"] = "Đổi mật khẩu thành công."
    return result


def authenticate_user(db: Session, payload: UserLoginRequest) -> AuthTokenResponse:
    """Xác thực email & mật khẩu, kiểm tra trạng thái hoạt động/xác thực và cấp cặp JWT."""
    normalized_email = (payload.email or "").strip().lower()
    user = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if (
        user is None
        or not user.password_hash
        or not verify_password(payload.password or "", user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email hoặc mật khẩu không chính xác.",
        )

    ensure_user_active_or_auto_unlock(db, user)

    if not (user.email_verified or user.phone_verified):
        unverified_headers = {"X-Auth-Verification-Channel": user.preferred_otp_channel or "email"}
        if user.phone:
            unverified_headers["X-Auth-Verification-Phone"] = f"+{user.phone}"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản chưa được xác thực. Vui lòng nhập mã OTP gửi qua Email hoặc SMS.",
            headers=unverified_headers,
        )

    return _build_auth_token_response(user)


def authenticate_with_google(db: Session, payload: GoogleLoginRequest) -> AuthTokenResponse:
    """Xác thực Google ID Token, tự động liên kết an toàn theo google_sub/email và cấp cặp JWT."""
    if not settings.google_oauth_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Đăng nhập bằng Google chưa được cấu hình.",
        )

    try:
        id_info = google_oauth.verify_google_id_token(payload.id_token)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token Google không hợp lệ hoặc đã hết hạn.",
        )

    if id_info.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email Google chưa được xác thực.",
        )

    google_sub = str(id_info["sub"]).strip()
    email = str(id_info["email"]).strip().lower()
    full_name = (str(id_info.get("name") or "").strip() or email.split("@", 1)[0])[:120]

    user = db.query(User).filter(User.google_sub == google_sub).first()
    if user is None:
        user = db.query(User).filter(func.lower(User.email) == email).first()

    if user is not None:
        ensure_user_active_or_auto_unlock(db, user)
        linked_now = False
        if not user.google_sub:
            user.google_sub = google_sub
            linked_now = True
        elif user.google_sub != google_sub:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email này đã được liên kết với một tài khoản Google khác.",
            )
        if not user.email_verified:
            user.email_verified = True
        db.add(user)
        try:
            db.flush()
            record_audit_log(
                db,
                actor_user_id=user.id,
                target_type="USER",
                target_id=str(user.id),
                target_user_id=user.id,
                action="USER_GOOGLE_LOGIN",
                summary=f"Đăng nhập bằng Google: {user.email}",
                metadata={"linked_existing_account": linked_now, "created_new_user": False},
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email này đã được liên kết với một tài khoản Google khác.",
            )
        db.refresh(user)
    else:
        user = User(
            email=email,
            password_hash=None,
            full_name=full_name,
            phone=None,
            role="USER",
            is_active=True,
            account_status="ACTIVE",
            email_verified=True,
            phone_verified=False,
            google_sub=google_sub,
            preferred_otp_channel="email",
            token_version=1,
        )
        db.add(user)
        try:
            db.flush()
            record_audit_log(
                db,
                actor_user_id=user.id,
                target_type="USER",
                target_id=str(user.id),
                target_user_id=user.id,
                action="USER_GOOGLE_LOGIN",
                summary=f"Đăng nhập bằng Google: {user.email}",
                metadata={"linked_existing_account": False, "created_new_user": True},
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Tài khoản Google hoặc email này đã tồn tại.",
            )
        db.refresh(user)

    return _build_auth_token_response(user)


def refresh_user_tokens(db: Session, refresh_token: str) -> AuthTokenResponse:
    """Xoay mới cặp Access/Refresh Token mà không phá vỡ phiên song song trên thiết bị khác."""
    payload = decode_jwt_token(refresh_token, expected_type="refresh")
    user_id = int(payload["sub"])

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tài khoản không tồn tại hoặc phiên đăng nhập không hợp lệ.",
        )

    if int(user.token_version) != int(payload["ver"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập đã hết hiệu lực. Vui lòng đăng nhập lại.",
        )

    ensure_user_active_or_auto_unlock(db, user)

    return _build_auth_token_response(user)


def logout_user(db: Session, user: User, revoke_all: bool = False) -> dict:
    """Đăng xuất phiên hiện tại hoặc thu hồi toàn bộ phiên trên mọi thiết bị qua token_version."""
    if revoke_all:
        user.token_version = int(user.token_version) + 1
        db.add(user)
        db.commit()
        db.refresh(user)
    return {"status": "logged_out", "revoked_all": bool(revoke_all)}


def seed_default_admin(db: Session) -> Optional[User]:
    """Khởi tạo idempotent tài khoản SUPER_ADMIN mặc định từ biến môi trường (không ghi đè mật khẩu cũ)."""
    email = (settings.ADMIN_SEED_EMAIL or "").strip().lower()
    password = (settings.ADMIN_SEED_PASSWORD or "").strip()
    full_name = (settings.ADMIN_SEED_FULL_NAME or "").strip() or "Quản trị viên Hệ thống"

    if not email or not password:
        return None

    existing = db.query(User).filter(func.lower(User.email) == email).first()
    if existing is not None:
        changed = False
        if existing.role != "SUPER_ADMIN":
            existing.role = "SUPER_ADMIN"
            changed = True
        if not existing.is_active:
            existing.is_active = True
            changed = True
        if existing.account_status != "ACTIVE":
            existing.account_status = "ACTIVE"
            existing.suspended_until = None
            existing.lock_reason = None
            existing.locked_at = None
            existing.locked_by_user_id = None
            changed = True
        if changed:
            db.add(existing)
            db.commit()
            db.refresh(existing)
        return existing

    admin_user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        role="SUPER_ADMIN",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        token_version=1,
    )
    db.add(admin_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return db.query(User).filter(func.lower(User.email) == email).first()

    db.refresh(admin_user)
    return admin_user
