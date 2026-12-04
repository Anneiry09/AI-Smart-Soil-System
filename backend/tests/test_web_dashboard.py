from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def test_root_dashboard_returns_html(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]


def test_static_mount_is_registered(client):
    # Kiểm tra ứng dụng đã mount StaticFiles tại /static
    mount_paths = [getattr(r, "path", None) for r in client.app.routes]
    assert "/static" in mount_paths
    assert STATIC_DIR.is_dir()
