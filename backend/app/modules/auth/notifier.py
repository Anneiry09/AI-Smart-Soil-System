"""Gửi mã OTP qua Gmail SMTP (SSL/STARTTLS) và SpeedSMS REST API."""

from email.message import EmailMessage
from email.utils import formataddr
import html
import smtplib
from typing import Any, Dict
from urllib.parse import quote

import httpx

from app.core.config import settings

SPEEDSMS_SEND_URL = "https://api.speedsms.vn/index.php/sms/send"


def send_email_otp(to_email: str, code: str, purpose: str) -> None:
    """Gửi mã OTP 6 chữ số qua SMTP (dùng SMTP_SSL khi cổng 465, ngược lại STARTTLS)."""
    if not settings.email_otp_enabled:
        raise RuntimeError("Dịch vụ gửi Email OTP chưa được cấu hình.")

    brand = settings.SMTP_FROM_NAME
    ttl_minutes = max(1, settings.OTP_EXPIRE_SECONDS // 60)

    if purpose == "REGISTER":
        subject = f"[{brand}] Mã xác thực tài khoản: {code}"
        action_label = "xác thực tài khoản"
    elif purpose == "RESET_PASSWORD":
        subject = f"[{brand}] Mã khôi phục mật khẩu: {code}"
        action_label = "khôi phục mật khẩu"
    elif purpose == "DELETE_ACCOUNT":
        subject = f"[{brand}] Mã xác nhận xóa tài khoản: {code}"
        action_label = "xác nhận xóa tài khoản"
    else:
        raise ValueError(f"Mục đích OTP không hợp lệ: {purpose}")

    extra_plain = ""
    extra_html = ""
    if purpose == "RESET_PASSWORD":
        base_url = (
            (settings.PUBLIC_WEB_URL or "https://smartsoil.duckdns.org").strip().rstrip("/")
            or "https://smartsoil.duckdns.org"
        )
        reset_url = f"{base_url}/?auth=reset&identifier={quote(to_email, safe='')}"
        safe_reset_url = html.escape(reset_url, quote=True)
        extra_plain = f"\nMở nhanh trang đặt lại mật khẩu: {reset_url}\n"
        extra_html = (
            f"<p>Mở nhanh trang đặt lại mật khẩu: "
            f"<a href=\"{safe_reset_url}\">{safe_reset_url}</a></p>"
        )
    elif purpose == "DELETE_ACCOUNT":
        extra_plain = (
            "\nCẢNH BÁO: Thao tác xóa tài khoản là vĩnh viễn và không thể khôi phục. "
            "Toàn bộ dữ liệu cá nhân sẽ bị xóa/ẩn danh và thiết bị sẽ được tự động gỡ kết nối.\n"
        )
        extra_html = (
            "<p style=\"color:#b91c1c;font-weight:600;\">"
            "CẢNH BÁO: Thao tác xóa tài khoản là vĩnh viễn và không thể khôi phục. "
            "Toàn bộ dữ liệu cá nhân sẽ bị xóa/ẩn danh và thiết bị sẽ được tự động gỡ kết nối."
            "</p>"
        )

    plain_body = (
        f"Xin chào,\n\n"
        f"Mã OTP {action_label} {brand} của bạn là: {code}\n"
        f"Mã có hiệu lực trong {ttl_minutes} phút. Vui lòng không chia sẻ mã này cho bất kỳ ai.\n"
        f"{extra_plain}\n"
        f"Nếu bạn không yêu cầu thao tác này, hãy bỏ qua email này.\n"
        f"Trân trọng,\n{brand}"
    )
    safe_brand = html.escape(brand)
    safe_code = html.escape(code)
    html_body = (
        f"<p>Xin chào,</p>"
        f"<p>Mã OTP {action_label} <strong>{safe_brand}</strong> của bạn là:</p>"
        f"<p style=\"font-size:24px;font-weight:700;letter-spacing:4px;\">{safe_code}</p>"
        f"<p>Mã có hiệu lực trong <strong>{ttl_minutes} phút</strong>. "
        f"Vui lòng không chia sẻ mã này cho bất kỳ ai.</p>"
        f"{extra_html}"
        f"<p>Nếu bạn không yêu cầu thao tác này, hãy bỏ qua email này.</p>"
        f"<p>Trân trọng,<br>{safe_brand}</p>"
    )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((brand, settings.SMTP_USERNAME))
    msg["To"] = to_email
    msg.set_content(plain_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    try:
        if settings.SMTP_PORT == 465:
            with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
                server.starttls()
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise RuntimeError(f"Không thể gửi email OTP qua SMTP ({type(exc).__name__}).") from exc


def send_sms_otp(to_phone: str, code: str, purpose: str) -> None:
    """Gửi mã OTP ASCII qua SpeedSMS REST API bằng HTTP Basic Auth (token, 'x')."""
    if not settings.sms_otp_enabled:
        raise RuntimeError("Dịch vụ gửi SMS OTP (SpeedSMS) chưa được cấu hình.")

    if purpose == "REGISTER":
        content = f"Ma xac thuc IOT_AI_SOIL cua ban la {code}. Hieu luc 5 phut."
    elif purpose == "RESET_PASSWORD":
        content = f"Ma khoi phuc mat khau IOT_AI_SOIL: {code}. Hieu luc 5 phut."
    elif purpose == "DELETE_ACCOUNT":
        content = f"Ma xac nhan xoa tai khoan IOT_AI_SOIL: {code}. Hieu luc 5 phut."
    else:
        raise ValueError(f"Mục đích OTP không hợp lệ: {purpose}")

    payload: Dict[str, Any] = {
        "to": [to_phone],
        "content": content,
        "sms_type": settings.SPEEDSMS_SMS_TYPE,
    }
    if settings.SPEEDSMS_SENDER:
        payload["sender"] = settings.SPEEDSMS_SENDER

    try:
        response = httpx.post(
            SPEEDSMS_SEND_URL,
            auth=(settings.SPEEDSMS_ACCESS_TOKEN, "x"),
            json=payload,
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Không thể kết nối tới SpeedSMS ({type(exc).__name__}).") from exc

    if response.status_code != 200:
        raise RuntimeError(f"SpeedSMS trả về mã lỗi HTTP {response.status_code}.")

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("Phản hồi từ SpeedSMS không phải JSON hợp lệ.") from exc

    if not isinstance(data, dict) or data.get("status") != "success":
        err_msg = data.get("message") if isinstance(data, dict) else "unknown error"
        raise RuntimeError(f"SpeedSMS gửi tin nhắn thất bại: {err_msg}")


def dispatch_otp(channel: str, destination: str, code: str, purpose: str) -> None:
    """Điểm điều phối duy nhất gửi OTP theo kênh 'email' hoặc 'sms'."""
    normalized = (channel or "").strip().lower()
    if normalized == "email":
        send_email_otp(destination, code, purpose)
    elif normalized == "sms":
        send_sms_otp(destination, code, purpose)
    else:
        raise ValueError(f"Kênh gửi OTP không hợp lệ: {channel}")
