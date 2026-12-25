"""Tests for PATCH /api/v1/auth/me (profile & avatar) and POST /api/v1/auth/me/change-password."""

import base64

from conftest import create_auth_user

from app.core.security import create_access_token, hash_password
from app.modules.auth.models import User

# Minimal valid 1x1 PNG image bytes
_TINY_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


def test_update_profile_name_and_avatar_validation(client, db_session):
    _, headers = create_auth_user(db_session, email="profile@smartsoil.vn")

    # Update name + preset color avatar
    r1 = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"full_name": "Nguyễn Văn Bình", "avatar_data": "preset:#157347"},
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["full_name"] == "Nguyễn Văn Bình"
    assert body1["avatar_data"] == "preset:#157347"

    # Update with valid PNG base64 data URI
    png_uri = f"data:image/png;base64,{_TINY_PNG_B64}"
    r2 = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"avatar_data": png_uri},
    )
    assert r2.status_code == 200
    assert r2.json()["avatar_data"] == png_uri

    # Clear avatar
    r3 = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"clear_avatar": True},
    )
    assert r3.status_code == 200
    assert r3.json()["avatar_data"] is None

    # Reject SVG / script payload (422)
    svg_uri = "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload=alert(1)/>").decode("ascii")
    r_svg = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"avatar_data": svg_uri},
    )
    assert r_svg.status_code == 422

    # Reject fake PNG magic bytes (422)
    fake_png = "data:image/png;base64," + base64.b64encode(b"<html>not a png</html>").decode("ascii")
    r_fake = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"avatar_data": fake_png},
    )
    assert r_fake.status_code == 422

    # Reject oversized (>200 KB) PNG (422)
    huge_png = "data:image/png;base64," + base64.b64encode(
        b"\x89PNG\r\n\x1a\n" + (b"\x00" * (210 * 1024))
    ).decode("ascii")
    r_big = client.patch(
        "/api/v1/auth/me",
        headers=headers,
        json={"avatar_data": huge_png},
    )
    assert r_big.status_code == 422


def test_change_password_for_password_and_google_only_users(client, db_session):
    user, headers = create_auth_user(
        db_session,
        email="changepw@smartsoil.vn",
    )
    user.password_hash = hash_password("OldPassword123!")
    db_session.commit()

    # Wrong current password -> 400
    r_wrong = client.post(
        "/api/v1/auth/me/change-password",
        headers=headers,
        json={"current_password": "WrongPassword99!", "new_password": "NewPassword456!"},
    )
    assert r_wrong.status_code == 400

    # Same password -> 400
    r_same = client.post(
        "/api/v1/auth/me/change-password",
        headers=headers,
        json={"current_password": "OldPassword123!", "new_password": "OldPassword123!"},
    )
    assert r_same.status_code == 400

    # Successful change returns fresh tokens and invalidates old login
    r_ok = client.post(
        "/api/v1/auth/me/change-password",
        headers=headers,
        json={"current_password": "OldPassword123!", "new_password": "NewPassword456!"},
    )
    assert r_ok.status_code == 200
    ok_body = r_ok.json()
    assert ok_body["access_token"]
    assert ok_body["refresh_token"]

    # Old JWT must now be rejected (token_version bumped)
    r_old_jwt = client.get("/api/v1/auth/me", headers=headers)
    assert r_old_jwt.status_code == 401

    # Fresh JWT works immediately
    r_new_jwt = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {ok_body['access_token']}"},
    )
    assert r_new_jwt.status_code == 200

    # Login with old password fails; new password succeeds
    r_login_old = client.post(
        "/api/v1/auth/login",
        json={"email": "changepw@smartsoil.vn", "password": "OldPassword123!"},
    )
    assert r_login_old.status_code == 401
    r_login_new = client.post(
        "/api/v1/auth/login",
        json={"email": "changepw@smartsoil.vn", "password": "NewPassword456!"},
    )
    assert r_login_new.status_code == 200

    # Passwordless Google user sets initial password without current_password
    google_user = User(
        email="googleonly@smartsoil.vn",
        password_hash=None,
        full_name="Người dùng Google",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        google_sub="google-sub-999",
        token_version=1,
    )
    db_session.add(google_user)
    db_session.commit()
    db_session.refresh(google_user)
    g_headers = {
        "Authorization": f"Bearer {create_access_token(google_user.id, google_user.role, google_user.token_version)}"
    }

    r_set = client.post(
        "/api/v1/auth/me/change-password",
        headers=g_headers,
        json={"new_password": "FirstPassword789!"},
    )
    assert r_set.status_code == 200
    assert r_set.json()["user"]["has_password"] is True
