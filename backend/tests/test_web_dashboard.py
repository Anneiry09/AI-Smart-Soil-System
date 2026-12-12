from pathlib import Path
import shutil
import subprocess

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


def test_index_html_has_four_tabs_and_clean_structure(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.text

    assert "/static/css/dashboard.css" in html
    for script in ("core.js", "telemetry.js", "ai.js", "map.js", "wifi.js"):
        assert f"/static/js/{script}" in html

    assert "Be+Vietnam+Pro" in html
    assert "IBM+Plex+Mono" in html
    assert 'role="tablist"' in html
    for tab in ("overview", "analytics", "map", "system"):
        assert f'id="tab-btn-{tab}"' in html
        assert f'id="panel-{tab}"' in html
    assert 'id="ai-deep-analysis"' in html
    assert "Smart Soil" in html
    assert "SQLite WAL" not in html
    assert "PostgreSQL 16" in html
    assert "<style>" not in html
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in html.lower()


def test_core_js_exposes_tab_navigation_and_polling_contract(client):
    res = client.get("/static/js/core.js")
    assert res.status_code == 200
    js = res.text
    for symbol in (
        "window.SoilDashboard",
        "activateTab",
        "onTabChange",
        "parseDateUTC",
        "formatTime",
        "escapeHtml",
        "manualRefresh",
        "adminFetch",
        "X-Admin-Key",
        "visibilitychange",
        "setDeviceMeasuring",
        "pendingTabRefresh",
    ):
        assert symbol in js


def test_telemetry_js_uses_light_chart_palette_and_handles_empty_states(client):
    res = client.get("/static/js/telemetry.js")
    assert res.status_code == 200
    js = res.text
    for symbol in (
        "fetchLatest",
        "fetchHistoryAndRender",
        "updateMetricStatus",
        "captureBrowserLocation",
        "startContinuousLocationSync",
        "stopContinuousLocationSync",
        "5s/mẫu",
        "NO_DATA",
        "badge-optimal",
        "badge-warning",
        "badge-danger",
        "SD.adminFetch",
    ):
        assert symbol in js
    assert "rgba(15, 25, 43" not in js
    assert "rgba(255, 255, 255, 0.04)" not in js
    assert "Be Vietnam Pro" in js
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in js.lower()


def test_index_html_reflects_5s_sampling_copy(client):
    html = client.get("/").text
    assert "5s/mẫu" in html
    assert "mỗi 5 giây" in html
    assert "mỗi 1 giây" not in html


def test_ai_js_handles_hardware_fault_and_preserves_checklist_state(client):
    res = client.get("/static/js/ai.js")
    assert res.status_code == 200
    js = res.text
    for symbol in (
        "fetchAIDiagnostic",
        "renderAIDiagnostic",
        "renderSoilProfile",
        "renderActionPlan",
        "reanalyzeAI",
        "is_hardware_error",
        "completedActionSteps",
    ):
        assert symbol in js
    assert "#34d399" not in js.lower()
    assert "#fca5a5" not in js.lower()
    assert "#fde68a" not in js.lower()
    assert "TP.HCM " not in js


def test_map_js_handles_tab_activation_and_light_popups(client):
    res = client.get("/static/js/map.js")
    assert res.status_code == 200
    js = res.text
    for symbol in (
        "invalidateSize",
        "onTabChange",
        "maxNativeZoom: 17",
        "maxZoom: 22",
        "confirmPinAction",
        "rebuildZoneBoundaryAction",
        "toggleBoundaryLockAction",
        "toggleManualBoundaryMode",
        "saveManualBoundaryAction",
        "undoManualBoundaryVertex",
        "cancelManualBoundaryMode",
        "removeSingleMapPoint",
        "clearManualPins",
        "vertex_count",
        "soil_profile_code",
        "syncInputs",
        "SD.adminFetch",
    ):
        assert symbol in js
    assert "p.record_id" not in js or "p.id ?? p.record_id" in js
    assert "source=pin_point" in js
    assert "source=manual_pin" not in js
    assert "/api/v1/farms/zones" in js
    assert "#0f172a" not in js.lower()
    assert "#34d399" not in js.lower()


def test_hardware_error_and_no_data_toggle_all_ai_layers(client):
    html = client.get("/").text
    ai_js = client.get("/static/js/ai.js").text
    tel_js = client.get("/static/js/telemetry.js").text
    assert 'id="ai-action-crops-section"' in html
    assert "ai-action-crops-section" in ai_js
    assert "ai-deep-analysis" in ai_js
    assert "ai-error-box" in tel_js
    assert "ai-action-crops-section" in tel_js


def test_index_html_has_boundary_lock_and_manual_draw_controls(client):
    html = client.get("/").text
    for token in (
        'id="geo-boundary-status"',
        'id="btn-toggle-boundary-lock"',
        "toggleBoundaryLockAction()",
        'id="btn-draw-boundary"',
        "toggleManualBoundaryMode()",
        'id="geo-draw-actions"',
        'id="geo-draw-count"',
        "undoManualBoundaryVertex()",
        "saveManualBoundaryAction()",
        "cancelManualBoundaryMode()",
    ):
        assert token in html, f"Thiếu phần tử điều khiển ranh giới trong index.html: {token}"


def test_wifi_js_and_index_wifi_management_card_contracts(client):
    html = client.get("/").text
    assert 'id="wifi-management-card"' in html
    assert "/static/js/wifi.js" in html
    assert 'href="http://192.168.4.1"' in html
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in html.lower()

    res = client.get("/static/js/wifi.js")
    assert res.status_code == 200
    js = res.text
    for symbol in (
        "buildWifiQrPayload",
        "submitWifiCommand",
        "forgetWifiNetwork",
        "fetchWifiOverview",
        "http://192.168.4.1",
        "SD.adminFetch",
    ):
        assert symbol in js, f"Thiếu symbol trong wifi.js: {symbol}"

    # Không gọi fetch() tới http://192.168.4.1 để tránh Mixed Content trên HTTPS
    assert "fetch('http://192.168.4.1" not in js
    assert 'fetch("http://192.168.4.1' not in js
    assert "fetch(`http://192.168.4.1" not in js
    assert 'onclick="forgetWifiNetwork' not in js
    assert "data-ssid" in js
    assert "button[data-ssid]" in js
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in js.lower()


def test_all_dashboard_js_files_have_valid_syntax():
    node_bin = shutil.which("node")
    if not node_bin:
        return
    js_dir = STATIC_DIR / "js"
    for name in ("core.js", "telemetry.js", "ai.js", "map.js", "wifi.js"):
        proc = subprocess.run(
            [node_bin, "--check", str(js_dir / name)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Lỗi cú pháp JS ở {name}: {proc.stderr}"
