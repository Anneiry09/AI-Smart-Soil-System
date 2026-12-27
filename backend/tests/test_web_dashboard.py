from pathlib import Path
import re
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
    for script in (
        "core.js",
        "farmer_labels.js",
        "telemetry.js",
        "ai.js",
        "map.js",
        "wifi.js",
        "landing.js",
        "firebase_phone.js",
        "auth.js",
        "admin_confirm.js",
        "admin.js",
    ):
        assert f"/static/js/{script}" in html
    assert "/static/js/gps_collector.js" not in html
    assert not (STATIC_DIR / "js" / "gps_collector.js").exists()

    # Đảm bảo farmer_labels.js nạp sau core.js và trước telemetry.js / map.js
    pos_core = html.index("/static/js/core.js")
    pos_labels = html.index("/static/js/farmer_labels.js")
    pos_tel = html.index("/static/js/telemetry.js")
    pos_map = html.index("/static/js/map.js")
    assert pos_core < pos_labels < pos_tel < pos_map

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
        "authFetch",
        "/api/v1/auth/refresh",
        "getActiveDeviceId",
        "downloadAuthenticatedFile",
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
        "fetchDeviceControl",
        "syncLiveStatus",
        "/control?heartbeat=false",
        "updateMetricStatus",
        "calibrated_data",
        "resetState",
        "NO_DATA",
        "badge-optimal",
        "badge-warning",
        "badge-danger",
        "SD.authFetch",
    ):
        assert symbol in js
    for removed in (
        "sendEsp32Control",
        "navigator.geolocation",
        "gpsCollector",
        "location-draft",
        "captureBrowserLocation",
        "startContinuousLocationSync",
        "stopContinuousLocationSync",
    ):
        assert removed not in js, f"Còn sót thao tác đo/GPS cũ trong telemetry.js: {removed}"
    assert "rgba(15, 25, 43" not in js
    assert "rgba(255, 255, 255, 0.04)" not in js
    assert "Be Vietnam Pro" in js
    for dark_hex in DARK_HEX_FORBIDDEN:
        assert dark_hex not in js.lower()


def test_index_html_reflects_5s_sampling_copy(client):
    html = client.get("/").text
    assert "mỗi 5 giây" in html
    assert "mỗi 1 giây" not in html
    assert "5s/mẫu" not in html
    assert 'id="live-status-bar"' in html
    assert "Sử dụng ứng dụng Mobile để đo đất và định vị GPS ngoài vườn." in html
    assert "Đo điểm này" not in html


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
        "rebuildZoneBoundaryAction",
        "toggleBoundaryLockAction",
        "toggleManualBoundaryMode",
        "saveManualBoundaryAction",
        "undoManualBoundaryVertex",
        "cancelManualBoundaryMode",
        "unlocateBatchAction",
        "removeSingleMapPoint",
        "clearManualPins",
        "resetState",
        "vertex_count",
        "soil_profile_code",
        "SD.authFetch",
        "fitMapToAllPoints",
        "marker-low-accuracy-dashed",
        "farmerLabels",
    ):
        assert symbol in js
    for removed in (
        "navigator.geolocation",
        "pin-point",
        "openConfirmPinModal",
        "openEditBatchLocationModal",
        "confirmPinAction",
        "centerMapToMyLocation",
        "gpsCollector",
    ):
        assert removed not in js, f"Còn sót thao tác GPS/ghim điểm cũ trong map.js: {removed}"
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
        "SD.authFetch",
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


def _extract_visible_text(html_fragment: str) -> str:
    without_comments = re.sub(r"<!--.*?-->", " ", html_fragment, flags=re.S)
    without_scripts = re.sub(r"<script\b[^>]*>.*?</script>", " ", without_comments, flags=re.S | re.I)
    without_tags = re.sub(r"<[^>]+>", " ", without_scripts)
    return re.sub(r"\s+", " ", without_tags).strip()


def test_farmer_friendly_ui_has_no_leaked_technical_jargon(client):
    labels_res = client.get("/static/js/farmer_labels.js")
    assert labels_res.status_code == 200
    assert "window.SoilDashboard" in labels_res.text

    html = client.get("/").text
    # Kiểm tra các thành phần nông dân chủ chốt trong HTML
    for expected in (
        "Sử dụng ứng dụng Mobile để đo đất và định vị GPS ngoài vườn.",
        "Bản đồ đất đã đo",
        "Xem toàn bộ vườn",
        "Để sau",
        "Độ phủ quanh mỗi điểm đo",
        "Ôm sát hình dáng vườn",
        "✓ Tốt",
        "! Theo dõi",
        "✕ Cần xử lý",
    ):
        assert expected in html, f"Thiếu nhãn nông dân: {expected}"

    # Tách các vùng hiển thị cho nông dân (Thanh trạng thái trực tiếp, Tab Tổng quan, Tab Bản đồ)
    # Không kiểm tra Tab 4 (#panel-system) vì đó là trang Hệ thống & Developer API
    ctrl_start = html.index('id="live-status-bar"')
    analytics_start = html.index('id="panel-analytics"')
    map_start = html.index('id="panel-map"')
    system_start = html.index('id="panel-system"')

    farmer_html = (
        html[ctrl_start:analytics_start]
        + "\n"
        + html[map_start:system_start]
    )
    visible_text = _extract_visible_text(farmer_html)
    visible_lower = visible_text.lower()

    forbidden_case_insensitive = (
        "convex hull",
        "concave hull",
        "voronoi",
        "buffer_m",
        "outlier",
        "raw_hull",
        "accuracy_m",
        "http polling",
        "tiến độ lô",
        "5s/mẫu",
        "epoch",
    )
    for term in forbidden_case_insensitive:
        assert term not in visible_lower, f"Lọt thuật ngữ kỹ thuật ra UI hiển thị: {term}"

    forbidden_exact = (
        "SINGLE_BATCH",
        "CONTINUOUS",
        "UNLOCATED",
        "PENDING_GPS",
        "DRAFT",
        "PORTABLE",
        "FIXED",
        "ESP32",
    )
    for token in forbidden_exact:
        assert token not in visible_text, f"Lọt mã kỹ thuật ra UI hiển thị: {token}"


def test_all_dashboard_js_files_have_valid_syntax():
    node_bin = shutil.which("node")
    if not node_bin:
        return
    js_dir = STATIC_DIR / "js"
    for name in (
        "core.js",
        "farmer_labels.js",
        "telemetry.js",
        "ai.js",
        "map.js",
        "wifi.js",
        "landing.js",
        "firebase_phone.js",
        "auth.js",
        "admin_confirm.js",
        "admin.js",
    ):
        proc = subprocess.run(
            [node_bin, "--check", str(js_dir / name)],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Lỗi cú pháp JS ở {name}: {proc.stderr}"


FORBIDDEN_LEGACY_TOKENS = ("smartsoil_admin_key", "X-Admin-Key", "ADMIN_API_KEY", "ESP32_SOIL_01", "adminFetch")


def test_no_legacy_admin_key_or_hardcoded_device_in_html_and_js(client):
    html = client.get("/").text
    assets = {"index.html": html}
    for js_path in sorted((STATIC_DIR / "js").glob("*.js")):
        assets[js_path.name] = js_path.read_text(encoding="utf-8")
    for name, content in assets.items():
        for token in FORBIDDEN_LEGACY_TOKENS:
            assert token not in content, f"Còn sót '{token}' trong {name}"
    assert "window.prompt" not in assets["core.js"]
    assert 'id="esp32-env-type"' not in html
    assert "esp32-env-type" not in assets["telemetry.js"]


def test_index_html_has_auth_screen_claim_modal_and_hidden_admin_panel(client):
    html = client.get("/").text
    for token in (
        'id="auth-screen"',
        'id="login-form"',
        'id="register-form"',
        'id="claim-modal"',
        'id="claim-code-input"',
        'id="device-state-banner"',
        'id="tab-btn-admin"',
        'id="panel-admin"',
        'id="btn-logout"',
    ):
        assert token in html, f"Thiếu phần tử giao diện: {token}"

    assert re.search(r'id="panel-admin"[^>]*\bhidden\b', html)
    assert re.search(r'id="tab-btn-admin"[^>]*\bhidden\b', html)
    # Không còn link tải file tĩnh không kèm Bearer token
    assert not re.search(r'<a[^>]+href="/api/v1/telemetry/[^"]*export', html)
    assert "/api/v1/telemetry/export-xlsx" in html
    assert "/api/v1/telemetry/raw/export-xlsx" in html

    pos_wifi = html.index("/static/js/wifi.js")
    assert pos_wifi < html.index("/static/js/auth.js") < html.index("/static/js/admin.js")


def test_auth_js_and_admin_js_contracts(client):
    auth_js = client.get("/static/js/auth.js").text
    for symbol in (
        "/api/v1/auth/login",
        "/api/v1/auth/register",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/devices/my",
        "/api/v1/devices/claim",
        "/unbind",
        "startDashboard",
    ):
        assert symbol in auth_js, f"Thiếu symbol trong auth.js: {symbol}"

    admin_js = client.get("/static/js/admin.js").text
    for symbol in (
        "/api/v1/admin/devices",
        "/api/v1/admin/users",
        "/api/v1/admin/overview",
        "/force-unbind",
        "/ownership-logs",
        "/calibration",
        "/test-mode",
        "ph_scale",
        "plain_api_key",
        "renderQrSvg",
        "SD.authFetch",
    ):
        assert symbol in admin_js, f"Thiếu symbol trong admin.js: {symbol}"


def test_core_js_authfetch_single_flight_refresh_contract(client):
    js = client.get("/static/js/core.js").text
    assert "refreshPromise" in js
    assert "Authorization" in js
    assert "Bearer" in js


def test_landing_page_soil_stratigraphy_and_auth_modal_contract(client):
    html = client.get("/").text
    for token in (
        'id="landing-view"',
        'id="landing-hero"',
        'id="strata-hero-topo"',
        'id="strata-horizon-wrap"',
        'id="strata-sprout"',
        'id="strata-earth"',
        'id="strata-canvas"',
        'id="strata-ruler"',
        'id="strata-ruler-fill"',
        'id="strata-depth-readout"',
        'id="strata-signal-note"',
        'id="btn-landing-login"',
        'id="btn-landing-register"',
        'id="btn-landing-nav-login"',
        'id="btn-landing-nav-register"',
        'id="btn-landing-return-app"',
        'id="btn-landing-open-dashboard"',
        'id="btn-landing-bottom-cta"',
        'id="btn-brand-landing"',
        'id="btn-auth-close"',
        "Mặt đất luôn im lặng.",
        "Cây trồng thì không.",
        "nongthinh.vn",
        "Trên bề mặt",
        "Trong tầng rễ",
        "Khi mọi thứ sáng tỏ",
        "−5 cm",
        "−18 cm",
        "−30 cm",
        "data-tilt",
        "/static/css/dashboard.css?v=",
        "/static/js/farmer_labels.js?v=",
    ):
        assert token in html, f"Thiếu thành phần Landing Page địa tầng 3D: {token}"

    # Đồng nhất nhãn nút header & Hero: "Tạo tài khoản" (không lệch "Đăng ký")
    assert 'id="btn-landing-nav-register">Tạo tài khoản<' in html
    assert 'id="btn-landing-register">Tạo tài khoản<' in html

    # Đã gỡ hoàn toàn chủ đề 3 tỉnh, ảnh nền cũ và từ khóa kỹ thuật khô trong #landing-view
    landing_start = html.index('id="landing-view"')
    auth_start = html.index('id="auth-screen"')
    landing_html = html[landing_start:auth_start]
    for removed in (
        "Quảng Ninh",
        "Khánh Hòa",
        "Đồng Nai",
        "quang-ninh.webp",
        "khanh-hoa.webp",
        "dong-nai.webp",
        "landing-region-pill",
        "images/regions",
        "Modbus",
        "Voronoi",
        "GNSS",
        "IoT",
    ):
        assert removed not in landing_html, f"Còn sót nội dung cũ/kỹ thuật trong #landing-view: {removed}"
    assert not (STATIC_DIR / "images" / "regions").exists()

    # Ẩn mặc định để tránh nhấp nháy khi người dùng đã có phiên JWT hợp lệ
    for hidden_id in ("landing-view", "auth-screen", "app-header", "app-main", "app-footer"):
        assert re.search(rf'id="{hidden_id}"[^>]*\bhidden\b', html), f"#{hidden_id} phải có thuộc tính hidden mặc định"

    assert re.search(r'id="auth-screen"[^>]*role="dialog"', html)
    assert re.search(r'id="auth-screen"[^>]*aria-modal="true"', html)

    # Đúng 3 lớp horizon parallax, 3 tầng địa tầng và 7 nút tín hiệu tương tác
    assert len(re.findall(r'class="strata-horizon-layer\b[^"]*"', landing_html)) == 3
    assert len(re.findall(r'data-strata-layer="[0-9]+"', landing_html)) == 3
    assert len(re.findall(r'class="strata-signal-btn\b[^"]*"', landing_html)) == 7

    # Không dùng glassmorphism (backdrop-filter) bên trong phần CSS của Landing Page
    css = client.get("/static/css/dashboard.css").text
    css_landing_start = css.index("LIVING SOIL STRATIGRAPHY 3D LANDING PAGE")
    css_auth_start = css.index("/* Auth Modal floating over the landing page */")
    assert "backdrop-filter" not in css[css_landing_start:css_auth_start]
    assert "min(90vw, 1440px)" in css[css_landing_start:css_auth_start]
    assert "position: sticky;" in css[css_landing_start:css_auth_start]
    assert "perspective: 1200px;" in css[css_landing_start:css_auth_start]

    landing_js = client.get("/static/js/landing.js").text
    for symbol in (
        "strata-canvas",
        "FOCAL_LENGTH",
        "sampleEarthColor",
        "applyHorizonParallax",
        "bindTiltCards",
        "updateScrollDepth",
        "pointermove",
        "prefers-reduced-motion",
        "visibilitychange",
        "openAuthModal",
        "closeAuthModal",
        "setAuthenticatedMode",
        "Escape",
        "SD.landing",
    ):
        assert symbol in landing_js, f"Thiếu symbol trong landing.js: {symbol}"

    for removed_js in ("quang-ninh", "khanh-hoa", "dong-nai"):
        assert removed_js not in landing_js

    auth_js = client.get("/static/js/auth.js").text
    for symbol in (
        "SD.landing.showLanding",
        "SD.landing.hideLanding",
        "SD.landing.openAuthModal",
        "SD.landing.closeAuthModal",
        "openLandingPreview",
        "returnToDashboardFromLanding",
    ):
        assert symbol in auth_js, f"Thiếu kết nối landing trong auth.js: {symbol}"

    # Regression guard: pill header reset về 'Chưa gắn máy' trong syncLiveStatus khi không có thiết bị
    tel_js = client.get("/static/js/telemetry.js").text
    assert "headerText.textContent = 'Chưa gắn máy'" in tel_js

    pos_wifi = html.index("/static/js/wifi.js")
    assert pos_wifi < html.index("/static/js/landing.js") < html.index("/static/js/auth.js")


def test_dashboard_regression_guards_for_hidden_reset_and_calibration(client):
    css = client.get("/static/css/dashboard.css").text
    assert re.search(r"\[hidden\]\s*\{[^}]*display:\s*none\s*!important", css)

    html = client.get("/").text
    assert 'id="live-status-bar"' in html
    assert 'id="wifi-management-card"' in html
    for removed_html in (
        "esp32-control-card",
        "confirm-pin-modal",
        "sendEsp32Control",
        "confirmPinAction",
        "centerMapToMyLocation",
    ):
        assert removed_html not in html, f"Còn sót nút đo/GPS cũ trong index.html: {removed_html}"

    # Tab ADMIN vẫn giữ nguyên đủ 4 trụ cột quản trị (bao gồm test-mode hiệu chuẩn)
    for admin_id in (
        'id="admin-provision-form"',
        'id="admin-calibration-form"',
        'id="admin-testmode-box"',
        'id="btn-admin-test-start"',
        'id="btn-admin-test-stop"',
        'id="admin-devices-tbody"',
        'id="admin-users-tbody"',
    ):
        assert admin_id in html, f"Thiếu thành phần quản trị trong #panel-admin: {admin_id}"

    tel_js = client.get("/static/js/telemetry.js").text
    assert "function resetState()" in tel_js
    assert "calibrated_data" in tel_js
    assert "clearCharts" in tel_js

    admin_js = client.get("/static/js/admin.js").text
    assert "function resetState()" in admin_js

    auth_js = client.get("/static/js/auth.js").text
    assert "SD.telemetry.resetState()" in auth_js
    assert "SD.map.resetState()" in auth_js
    assert "SD.admin.resetState()" in auth_js


def test_web_auth_otp_forgot_password_and_google_contracts(client):
    html = client.get("/").text
    assert "/static/css/dashboard.css?v=20261228a" in html
    for script in (
        "core.js",
        "farmer_labels.js",
        "telemetry.js",
        "ai.js",
        "map.js",
        "wifi.js",
        "landing.js",
        "firebase_phone.js",
        "auth.js",
        "admin_confirm.js",
        "admin.js",
    ):
        assert f"/static/js/{script}?v=20261228a" in html, f"Chưa bump cache-busting cho {script}"

    assert html.index("/static/js/firebase_phone.js?v=20261228a") < html.index("/static/js/auth.js?v=20261228a")
    assert html.count("SMS (Firebase)") == 3
    assert 'id="firebase-recaptcha-container"' in html
    assert "firebase-app-compat.js" not in html, "Firebase JS SDK phải lazy-load, không nạp sẵn trên index.html"
    assert "firebase-auth-compat.js" not in html, "Firebase JS SDK phải lazy-load, không nạp sẵn trên index.html"

    assert 'id="auth-tab-register"' in html
    assert ">Tạo tài khoản<" in html[html.index('id="auth-tab-register"'):html.index('id="auth-tab-register"') + 120]

    for token in (
        'id="auth-screen"',
        'id="auth-tab-login"',
        'id="login-form"',
        'id="register-form"',
        'id="btn-forgot-password"',
        'id="register-channel-picker"',
        'id="forgot-channel-picker"',
        'id="otp-channel-wrap"',
        'id="otp-channel-picker"',
        "auth-channel-picker",
        'id="otp-verify-form"',
        'id="otp-verify-hint"',
        'id="otp-code-input"',
        'id="otp-error"',
        'id="btn-otp-submit"',
        'id="btn-otp-resend"',
        'id="btn-otp-back"',
        'id="forgot-password-form"',
        'id="forgot-identifier"',
        'id="forgot-error"',
        'id="btn-forgot-submit"',
        'id="btn-forgot-back"',
        'id="reset-password-form"',
        'id="reset-hint"',
        'id="reset-code-input"',
        'id="reset-new-password"',
        'id="reset-error"',
        'id="btn-reset-submit"',
        'id="btn-reset-resend"',
        'id="btn-reset-back"',
        'id="google-signin-wrap"',
        'id="google-signin-btn"',
        'id="google-error"',
        'id="login-notice"',
        'id="btn-auth-close"',
    ):
        assert token in html, f"Thiếu phần tử auth mới trong index.html: {token}"

    for hidden_id in (
        "otp-verify-form",
        "otp-channel-wrap",
        "forgot-password-form",
        "reset-password-form",
        "google-signin-wrap",
    ):
        assert re.search(rf'id="{hidden_id}"[^>]*\bhidden\b', html), f"#{hidden_id} phải ẩn mặc định"

    auth_js = client.get("/static/js/auth.js").text
    for symbol in (
        "/api/v1/auth/config",
        "/api/v1/auth/verify-otp",
        "/api/v1/auth/verify-phone-firebase",
        "/api/v1/auth/resend-otp",
        "/api/v1/auth/forgot-password",
        "/api/v1/auth/reset-password",
        "/api/v1/auth/reset-password-firebase",
        "/api/v1/auth/google",
        "https://accounts.google.com/gsi/client",
        "verification_channel",
        "requires_verification",
        "firebase_web_config",
        "SD.firebasePhone",
        "X-Auth-Verification-Phone",
        "Retry-After",
        "loadMyDevices",
        "openClaimModal",
        "closeClaimModal",
        "switchAuthMode",
        "renderDeviceOwnershipState",
    ):
        assert symbol in auth_js, f"Thiếu symbol auth mới trong auth.js: {symbol}"

    firebase_phone_res = client.get("/static/js/firebase_phone.js")
    assert firebase_phone_res.status_code == 200
    firebase_phone_js = firebase_phone_res.text
    for symbol in (
        "SD.firebasePhone",
        "isConfigured",
        "normalizeVnPhoneToE164",
        "sendSmsCode",
        "confirmSmsCode",
        "hasPendingConfirmation",
        "reset",
        "signInWithPhoneNumber",
        "RecaptchaVerifier",
        "firebase-recaptcha-container",
        "firebase-app-compat.js",
        "firebase-auth-compat.js",
    ):
        assert symbol in firebase_phone_js, f"Thiếu symbol trong firebase_phone.js: {symbol}"

    admin_js = client.get("/static/js/admin.js").text
    assert '<option value="sms">' not in admin_js, "Admin drawer không còn hỗ trợ gửi reset qua SMS server-side"

    for asset_name, asset_text in (
        ("index.html", html),
        ("auth.js", auth_js),
        ("admin.js", admin_js),
        ("firebase_phone.js", firebase_phone_js),
    ):
        assert "speedsms" not in asset_text.lower(), f"Còn sót SpeedSMS trong {asset_name}"

    assert "width: 380," not in auth_js, "auth.js không được hardcode width: 380 trong renderButton"
    assert "targetWidth" in auth_js and "clientWidth" in auth_js
    assert "signin_with" in auth_js, "auth.js phải dùng nhãn ngắn signin_with khi khung hẹp (< 310px)"
    assert "X-Auth-Verification-Channel" in auth_js
    assert "/^Value error,\\s*/i" in auth_js

    css = client.get("/static/css/dashboard.css").text
    for selector in (
        ".auth-channel-picker",
        ".auth-channel-option",
        ".auth-otp-input",
        ".auth-link-btn",
        ".auth-row-between",
        ".auth-hint",
        ".auth-notice",
        ".auth-divider",
        ".google-signin-wrap",
    ):
        assert selector in css, f"Thiếu CSS auth mới: {selector}"


def test_web_rbac_reset_deeplink_drawer_and_danger_confirm_contracts(client):
    core_js = client.get("/static/js/core.js").text
    for symbol in (
        "STAFF_ROLES",
        "SUPER_ADMIN",
        "ADMIN",
        "TECHNICIAN",
        "getUserRole",
        "hasRole",
        "isAdmin",
    ):
        assert symbol in core_js, f"Thiếu RBAC helper trong core.js: {symbol}"

    auth_js = client.get("/static/js/auth.js").text
    assert "user.role === 'ADMIN'" not in auth_js, "auth.js không được hardcode user.role === 'ADMIN'"
    for symbol in (
        "SD.isAdmin()",
        "Siêu quản trị",
        "Quản trị",
        "Kỹ thuật viên",
        "handleResetDeepLinkIfPresent",
        "URLSearchParams",
        "auth === 'reset'",
        "replaceState",
    ):
        assert symbol in auth_js, f"Thiếu RBAC/deep-link trong auth.js: {symbol}"

    html = client.get("/").text
    for token in (
        'id="admin-detail-drawer-backdrop"',
        'id="admin-detail-drawer"',
        'id="admin-drawer-title"',
        'id="admin-drawer-subtitle"',
        'id="admin-drawer-badges"',
        'id="admin-drawer-body"',
        'id="admin-drawer-footer"',
        'id="btn-admin-drawer-close"',
        'id="admin-danger-modal"',
        'id="admin-danger-title"',
        'id="admin-danger-banner"',
        'id="admin-danger-message"',
        'id="admin-danger-impact-list"',
        'id="admin-danger-duration"',
        'id="admin-danger-reason-input"',
        'id="admin-danger-match-input"',
        'id="btn-admin-danger-cancel"',
        'id="btn-admin-danger-confirm"',
    ):
        assert token in html, f"Thiếu markup drawer/danger modal trong index.html: {token}"

    assert re.search(r'id="admin-detail-drawer-backdrop"[^>]*\bhidden\b', html)
    assert re.search(r'id="admin-danger-modal"[^>]*\bhidden\b', html)
    assert html.index("/static/js/admin_confirm.js?v=20261228a") < html.index("/static/js/admin.js?v=20261228a")

    confirm_res = client.get("/static/js/admin_confirm.js")
    assert confirm_res.status_code == 200
    confirm_js = confirm_res.text
    for symbol in (
        "SD.adminUi",
        "openDrawer",
        "closeDrawer",
        "confirmDanger",
        "SD.escapeHtml",
    ):
        assert symbol in confirm_js, f"Thiếu symbol trong admin_confirm.js: {symbol}"
    assert "window.confirm" not in confirm_js, "admin_confirm.js không được dùng window.confirm"
    assert "window.prompt" not in confirm_js, "admin_confirm.js không được dùng window.prompt"

    css = client.get("/static/css/dashboard.css").text
    for selector in (
        ".admin-drawer-backdrop",
        ".admin-drawer",
        ".admin-danger-modal",
        ".admin-danger-banner",
        ".admin-impact-list",
    ):
        assert selector in css, f"Thiếu CSS drawer/danger modal: {selector}"


def test_web_admin_five_subtabs_filters_activity_and_no_native_dialogs(client):
    html = client.get("/").text

    # 5 sub-tab buttons & 5 view panels
    for key in ("overview", "devices", "calibration", "users", "admins"):
        assert f'id="admin-subtab-{key}"' in html, f"Thiếu nút sub-tab {key}"
        assert f'data-admin-subtab="{key}"' in html, f"Thiếu data-admin-subtab={key}"
        assert f'id="admin-view-{key}"' in html, f"Thiếu panel sub-tab {key}"

    # 4 sub-tab panels không mặc định phải hidden
    for hidden_view in (
        "admin-view-devices",
        "admin-view-calibration",
        "admin-view-users",
        "admin-view-admins",
        "admin-user-modal",
    ):
        assert re.search(rf'id="{hidden_view}"[^>]*\bhidden\b', html), (
            f"#{hidden_view} phải ẩn mặc định"
        )

    # Preserved legacy IDs + new overview/activity/filter/admin IDs
    for token in (
        'id="admin-provision-form"',
        'id="admin-calibration-form"',
        'id="admin-testmode-box"',
        'id="btn-admin-test-start"',
        'id="btn-admin-test-stop"',
        'id="admin-devices-tbody"',
        'id="admin-users-tbody"',
        'id="admin-activity-feed"',
        'id="admin-activity-filter"',
        'id="admin-device-search"',
        'id="admin-device-status-filter"',
        'id="admin-user-search"',
        'id="admin-user-status-filter"',
        'id="admin-user-verified-filter"',
        'id="admin-user-device-filter"',
        'id="admin-user-from-date"',
        'id="admin-user-to-date"',
        'id="btn-admin-user-filter-apply"',
        'id="btn-admin-user-filter-reset"',
        'id="btn-admin-create-user"',
        'id="btn-admin-create-staff"',
        'id="admin-user-modal"',
        'id="admin-admins-tbody"',
        'id="admin-roles-matrix"',
    ):
        assert token in html, f"Thiếu phần tử giao diện Admin 5 sub-tab: {token}"

    admin_js = client.get("/static/js/admin.js").text
    assert "window.confirm" not in admin_js, "admin.js không được dùng window.confirm"
    assert "window.prompt" not in admin_js, "admin.js không được dùng window.prompt"
    assert "window.alert" not in admin_js, "admin.js không được dùng window.alert"

    for symbol in (
        "SD.adminUi.openDrawer",
        "SD.adminUi.confirmDanger",
        "SD.adminUi.closeDrawer",
        "SD.escapeHtml",
        "SD.getUserRole",
        "switchSubTab",
        "resetState",
        "/api/v1/admin/activity",
        "/api/v1/admin/admins",
        "/api/v1/admin/roles-matrix",
        "/suspend",
        "/ban",
        "/unlock",
        "/force-logout",
        "/send-reset-password",
        "/verify",
    ):
        assert symbol in admin_js, f"Thiếu symbol/endpoint mới trong admin.js: {symbol}"

    # Review Focus #5: resetState() phải đóng drawer
    reset_pos = admin_js.index("function resetState()")
    assert "closeDrawer()" in admin_js[reset_pos:], "resetState() phải gọi SD.adminUi.closeDrawer()"

    css = client.get("/static/css/dashboard.css").text
    for selector in (
        ".admin-subtabs",
        ".admin-subtab-btn",
        ".admin-filter-bar",
        ".admin-activity-feed",
        ".admin-activity-item",
        ".admin-drawer-section",
        ".admin-drawer-actions",
        ".admin-role-matrix",
        ".admin-user-modal-card",
    ):
        assert selector in css, f"Thiếu CSS Admin 5 sub-tab: {selector}"


def test_web_profile_privacy_modal_and_super_admin_delete_contracts(client):
    html = client.get("/").text

    # #user-chip là button tương tác mở modal Hồ sơ & Quyền riêng tư
    assert re.search(
        r'<button[^>]+class="user-chip user-chip-btn"[^>]+id="user-chip"[^>]*\bhidden\b',
        html,
    ), "#user-chip phải là <button class='user-chip user-chip-btn' hidden>"
    assert 'id="user-chip-name"' in html

    # Bộ lọc trạng thái Admin có tùy chọn DELETED
    assert '<option value="DELETED">' in html

    # Tất cả ID mới của #profile-privacy-modal
    for token in (
        'id="profile-privacy-modal"',
        'id="btn-profile-modal-close"',
        'id="profile-meta-grid"',
        'id="btn-profile-export-data"',
        'id="profile-privacy-feedback"',
        'id="profile-delete-section"',
        'id="profile-delete-keep-anon"',
        'id="profile-delete-password-wrap"',
        'id="profile-delete-password"',
        'id="profile-delete-otp-wrap"',
        'id="btn-profile-delete-send-otp"',
        'id="profile-delete-otp-input"',
        'id="profile-delete-otp-hint"',
        'id="profile-delete-confirm-input"',
        'id="profile-delete-error"',
        'id="btn-profile-delete-submit"',
        "XOA TAI KHOAN",
        "13/2023/NĐ-CP",
    ):
        assert token in html, f"Thiếu phần tử hồ sơ/quyền riêng tư trong index.html: {token}"

    assert re.search(r'id="profile-privacy-modal"[^>]*\brole="dialog"', html)
    assert re.search(r'id="profile-privacy-modal"[^>]*\baria-modal="true"', html)
    assert re.search(r'id="profile-privacy-modal"[^>]*\bhidden\b', html)
    assert re.search(r'id="profile-delete-otp-wrap"[^>]*\bhidden\b', html)
    assert re.search(r'id="btn-profile-delete-submit"[^>]*\bdisabled\b', html)

    # Checkbox opt-in ẩn danh dữ liệu đất TUYỆT ĐỐI KHÔNG được tick sẵn
    anon_input_match = re.search(r'<input[^>]*id="profile-delete-keep-anon"[^>]*>', html)
    assert anon_input_match is not None
    assert "checked" not in anon_input_match.group(0).lower(), (
        "#profile-delete-keep-anon không được có thuộc tính checked mặc định"
    )

    auth_js = client.get("/static/js/auth.js").text
    for symbol in (
        "/api/v1/auth/me/export-data",
        "/api/v1/auth/me/delete-otp",
        "/api/v1/auth/me/delete",
        "smartsoil-personal-data.json",
        "XOA TAI KHOAN",
        "keep_anonymized_soil_data",
        "openProfileModal",
        "closeProfileModal",
        "SD.escapeHtml",
        "SD.stopDashboard()",
        "SD.clearSession()",
        "resetClientUiState()",
    ):
        assert symbol in auth_js, f"Thiếu symbol profile/delete trong auth.js: {symbol}"

    reset_fn_pos = auth_js.index("function resetClientUiState()")
    reset_fn_end = auth_js.index("function showAuthScreen", reset_fn_pos)
    assert "closeProfileModal()" in auth_js[reset_fn_pos:reset_fn_end], (
        "resetClientUiState() phải gọi closeProfileModal()"
    )

    # Không dùng native dialog trong luồng hồ sơ/xóa tài khoản của auth.js
    profile_block_start = auth_js.index("function setProfileFeedback")
    profile_block_end = auth_js.index("async function handleClaimSubmit", profile_block_start)
    profile_block = auth_js[profile_block_start:profile_block_end]
    for native_dialog in ("window.confirm", "window.prompt", "window.alert"):
        assert native_dialog not in profile_block, (
            f"Luồng hồ sơ/xóa tài khoản trong auth.js không được dùng {native_dialog}"
        )

    admin_js = client.get("/static/js/admin.js").text
    for symbol in (
        "status === 'DELETED'",
        "Đã xóa",
        "Tài khoản này đã được xóa và ẩn danh hóa PII.",
        "btn-drawer-delete-user",
        "handleDeleteUser",
        "/delete",
        "keep_anonymized_soil_data: false",
        "SD.adminUi.confirmDanger",
        "SD.adminUi.closeDrawer()",
    ):
        assert symbol in admin_js, f"Thiếu symbol xóa user / DELETED trong admin.js: {symbol}"

    for native_dialog in ("window.confirm", "window.prompt", "window.alert"):
        assert native_dialog not in admin_js, f"admin.js không được dùng {native_dialog}"

    css = client.get("/static/css/dashboard.css").text
    for selector in (
        ".user-chip-btn",
        ".profile-privacy-card",
        ".profile-policy-box",
        ".profile-danger-zone",
    ):
        assert selector in css, f"Thiếu CSS hồ sơ/quyền riêng tư: {selector}"

    node_bin = shutil.which("node")
    if node_bin:
        js_dir = STATIC_DIR / "js"
        for name in (
            "core.js",
            "farmer_labels.js",
            "telemetry.js",
            "ai.js",
            "map.js",
            "wifi.js",
            "landing.js",
            "firebase_phone.js",
            "auth.js",
            "admin_confirm.js",
            "admin.js",
        ):
            proc = subprocess.run(
                [node_bin, "--check", str(js_dir / name)],
                capture_output=True,
                text=True,
            )
            assert proc.returncode == 0, f"Lỗi cú pháp JS ở {name}: {proc.stderr}"


def test_cross_account_reset_clears_ai_stage_card_and_cached_zones(client):
    auth_js = client.get("/static/js/auth.js").text
    ai_js = client.get("/static/js/ai.js").text
    telemetry_js = client.get("/static/js/telemetry.js").text
    core_js = client.get("/static/js/core.js").text

    reset_fn_pos = auth_js.index("function resetClientUiState()")
    reset_fn_end = auth_js.index("function showAuthScreen", reset_fn_pos)
    reset_body = auth_js[reset_fn_pos:reset_fn_end]
    assert "SD.ai.resetState()" in reset_body

    assert "function resetState()" in ai_js
    assert "function clearDiagnosticView()" in ai_js
    assert "cachedZones = []" in ai_js
    assert "selectedZoneId = null" in ai_js
    assert "sessionEpoch" in ai_js
    assert "stageCard.hidden = true" in ai_js

    assert "ai-stage-analysis-card" in telemetry_js
    assert "SD.ai.clearDiagnosticView()" in telemetry_js
    assert "_storageSet(ACTIVE_DEVICE_KEY, '')" in core_js


def test_web_ai_v2_sync_contracts_and_farmer_friendly_guards(client):
    html = client.get("/").text
    ai_js = client.get("/static/js/ai.js").text
    css = client.get("/static/css/dashboard.css").text

    for dom_id in (
        'id="ai-sensor-guard-banner"',
        'id="ai-health-label-vi"',
        'id="ai-npk-lock-banner"',
        'id="ai-confidence-advisory"',
        'id="ai-meas-meta-details"',
        'id="ai-meas-meta-body"',
        'id="ai-target-crop-card"',
        'id="ai-zone-soil-type-select"',
        'id="ai-gemini-feedback"',
        'id="season-new-year-wrap"',
        'id="season-use-year-only"',
        'id="season-new-year"',
        'id="btn-stage-suggestion-apply"',
    ):
        assert dom_id in html, f"Thiếu phần tử AI v2.0.1 trong index.html: {dom_id}"

    assert 'min="1970-01-01"' in html

    for symbol in (
        "SENSOR_GUARD_LABELS_VI",
        "resolveScoreRingClass",
        "renderSensorGuardBanner",
        "renderNpkLockBanner",
        "renderMeasurementMetadata",
        "renderTargetCropEvaluation",
        "syncZoneSoilTypeSelect",
        "syncSeasonPlantedYearUi",
        "parseRetryAfterSeconds",
        "soil_texture_presets",
        "AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE",
        "rate_limited",
    ):
        assert symbol in ai_js, f"Thiếu symbol AI v2.0.1 trong ai.js: {symbol}"

    for selector in (
        ".ai-sensor-guard-banner",
        ".ai-npk-lock-banner",
        ".ai-confidence-advisory",
        ".ai-meas-meta-details",
        ".ai-target-crop-card",
        ".ai-gemini-feedback",
    ):
        assert selector in css, f"Thiếu CSS AI v2.0.1 trong dashboard.css: {selector}"


