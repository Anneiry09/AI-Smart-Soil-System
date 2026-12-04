from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"

DARK_HEX_FORBIDDEN = ("#070d18", "#0f192b", "#132238", "#0b1424")
REQUIRED_TOKENS = (
    "--surface-canvas: #F6F8F7",
    "--surface-elevated: #FFFFFF",
    "--surface-subtle: #EEF3F0",
    "--border-hairline: #DCE5E0",
    "--ink-primary: #13221C",
    "--ink-secondary: #4E625A",
    "--accent-botanical: #157347",
    "--accent-water: #0284C7",
)


def test_root_dashboard_returns_html(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]


def test_static_mount_is_registered(client):
    # Kiểm tra ứng dụng đã mount StaticFiles tại /static
    mount_paths = [getattr(r, "path", None) for r in client.app.routes]
    assert "/static" in mount_paths
    assert STATIC_DIR.is_dir()


def test_dashboard_css_tokens_and_light_invariants(client):
    res = client.get("/static/css/dashboard.css")
    assert res.status_code == 200
    css = res.text
    for token in REQUIRED_TOKENS:
        assert token.lower() in css.lower(), f"Thiếu token: {token}"
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in css.lower(), f"Còn sót màu nền tối cũ: {dark_hex}"
    assert "Be Vietnam Pro" in css
    assert "IBM Plex Mono" in css
    assert "@media (max-width: 1024px)" in css
    assert "@media (max-width: 768px)" in css
    assert "prefers-reduced-motion" in css
    assert ":focus-visible" in css
    assert "text-transform: uppercase" not in css.lower()
