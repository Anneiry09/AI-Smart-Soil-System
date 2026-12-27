import json
import httpx

from app.modules.soil_ai.gemini_client import (
    GeminiSoilAnalyzer,
    GeminiSoilInput,
    build_gemini_user_payload,
    get_gemini_rate_limit_remaining_seconds,
    normalize_gemini_evaluation,
    reset_gemini_runtime_guards,
)


def _sample_gemini_json() -> dict:
    return {
        "health_score": 78.5,
        "health_code": "GOOD",
        "health_label_vi": "Đất khỏe",
        "risk_level": "LOW",
        "primary_risk": "Thổ nhưỡng ổn định",
        "overall_title": "Đất cân bằng, phù hợp sinh trưởng",
        "overall_summary": "Độ ẩm, pH và EC đang trong vùng thuận lợi cho cà phê giai đoạn nuôi trái.",
        "soil_profile": {
            "profile_code": "DAT_CHUA_NHE",
            "profile_name": "Đất đỏ bazan chua nhẹ",
            "common_match": "Đất bazan Tây Nguyên thoát nước tốt",
            "tags": ["Chua nhẹ", "Thoát nước tốt"],
            "measurement_warnings": [],
        },
        "pillars": [
            {
                "key": "physical",
                "title": "Ẩm & Nhiệt độ",
                "value_text": "32.0% · 24.5°C",
                "status": "TOT",
                "status_vi": "Ổn định",
                "short_note": "Độ ẩm và nhiệt độ đất phù hợp vùng rễ.",
            }
        ],
        "crop_recommendations": [
            {"crop_vi": "Cà phê Robusta", "crop_en": "Robusta Coffee", "confidence_percent": 91.0},
            {"crop_vi": "Hồ tiêu", "crop_en": "Black Pepper", "confidence_percent": 82.0},
        ],
        "action_plan": [
            {
                "step": 1,
                "priority": "CHAM_SOC",
                "priority_vi": "Chăm sóc",
                "title": "Duy trì ẩm đều và bổ sung hữu cơ",
                "detail": "Tủ gốc giữ ẩm và kiểm tra lại pH định kỳ 30 ngày.",
            }
        ],
        "target_crop_evaluation": {
            "crop_id": "coffee_robusta",
            "crop_vi": "Cà phê Robusta",
            "confidence_percent": 91.0,
            "recommended": True,
            "recommendation_tier": "HIGH_SUITABILITY",
            "tier_label_vi": "Rất phù hợp",
            "advisory_vi": "Điều kiện thực địa phù hợp tốt với cà phê Robusta.",
        },
        "stage_soil_analysis": {
            "growth_stage": "fruiting",
            "growth_stage_vi": "Nuôi trái",
            "stage_score": 84.0,
            "stage_status": "OPTIMAL",
            "stage_status_vi": "Thuận lợi",
            "stage_warnings": [],
            "parameter_checks": [
                {
                    "key": "ph",
                    "label_vi": "Độ pH đất",
                    "current_text": "5.30",
                    "target_text": "5.0–6.2",
                    "status": "OPTIMAL",
                    "status_vi": "Đạt chuẩn",
                    "note_vi": "Độ pH nằm trong ngưỡng thích hợp.",
                }
            ],
        },
    }


def test_build_payload_is_independent_and_flags_rs485_npk():
    inp = GeminiSoilInput(
        moisture=32.0,
        temperature=24.5,
        ec=380.0,
        ph=5.3,
        nitrogen=None,
        phosphorus=40.0,
        potassium=None,
        npk_is_lab_verified=False,
        latitude=12.825,
        longitude=108.075,
        target_crop_id="coffee_robusta",
        growth_stage="fruiting",
    )
    payload = build_gemini_user_payload(inp)
    assert payload["sensor_readings"]["nitrogen_mg_kg"] is None
    assert payload["sensor_readings"]["phosphorus_mg_kg"] == 40.0
    assert payload["sensor_readings"]["potassium_mg_kg"] is None
    assert payload["npk_reliability"] == "rs485_ec_interpolated_low_accuracy"
    assert "soil_health" not in payload
    assert "sqi_score" not in payload


def test_normalize_injects_rs485_npk_disclaimer_and_clamps_scores():
    inp = GeminiSoilInput(
        moisture=32.0,
        temperature=24.5,
        ec=380.0,
        ph=5.3,
        nitrogen=55.0,
        phosphorus=40.0,
        potassium=140.0,
        npk_is_lab_verified=False,
        target_crop_id="coffee_robusta",
        growth_stage="fruiting",
    )
    raw = _sample_gemini_json()
    raw["health_score"] = 118.0
    raw["risk_level"] = "invalid_level"
    norm = normalize_gemini_evaluation(raw, inp, model_used="gemini-3-flash-preview")
    assert norm["provider"] == "gemini"
    assert norm["is_hardware_error"] is False
    assert norm["soil_health"]["health_score"] == 100.0
    assert norm["soil_health"]["model_version"] == "gemini-3-flash-preview"
    assert norm["risk_level"] == "MEDIUM"
    assert any("nội suy" in w.lower() for w in norm["soil_profile"]["measurement_warnings"])
    assert "nội suy" in norm["stage_soil_analysis"]["npk_disclaimer_vi"].lower()
    assert norm["target_crop_evaluation"]["suitability_score"] == 0.91


def test_analyzer_falls_back_on_404_and_never_leaks_api_key():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), dict(request.headers)))
        assert "key=" not in str(request.url)
        assert request.headers.get("x-goog-api-key") == "secret-test-key"
        if "gemini-3-flash-preview" in str(request.url):
            return httpx.Response(404, json={"error": {"message": "Model not found"}})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(_sample_gemini_json())}]}}
                ]
            },
        )

    analyzer = GeminiSoilAnalyzer(
        api_key="secret-test-key",
        primary_model="gemini-3-flash-preview",
        fallback_model="gemini-2.5-flash",
        timeout_seconds=10.0,
        transport=httpx.MockTransport(handler),
    )
    outcome = analyzer.analyze(
        GeminiSoilInput(
            moisture=32.0,
            temperature=24.5,
            ec=380.0,
            ph=5.3,
            nitrogen=55.0,
            phosphorus=40.0,
            potassium=140.0,
        )
    )
    assert outcome.ok is True
    assert outcome.model_used == "gemini-2.5-flash"
    assert len(calls) == 2
    assert outcome.evaluation is not None
    assert outcome.evaluation["soil_health"]["health_score"] == 78.5


def test_analyzer_handles_timeout_and_malformed_json_without_raising():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out for secret-test-key")

    analyzer = GeminiSoilAnalyzer(
        api_key="secret-test-key",
        primary_model="gemini-3-flash-preview",
        fallback_model="gemini-2.5-flash",
        timeout_seconds=1.0,
        transport=httpx.MockTransport(timeout_handler),
    )
    outcome = analyzer.analyze(
        GeminiSoilInput(
            moisture=32.0,
            temperature=24.5,
            ec=380.0,
            ph=5.3,
            nitrogen=None,
            phosphorus=None,
            potassium=None,
        )
    )
    assert outcome.ok is False
    assert outcome.evaluation is None
    assert "secret-test-key" not in (outcome.error_message or "")

    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "{not valid json"}]}}]},
        )

    analyzer_bad = GeminiSoilAnalyzer(
        api_key="secret-test-key",
        primary_model="gemini-3-flash-preview",
        fallback_model="gemini-2.5-flash",
        timeout_seconds=5.0,
        transport=httpx.MockTransport(bad_json_handler),
    )
    bad_outcome = analyzer_bad.analyze(
        GeminiSoilInput(
            moisture=32.0,
            temperature=24.5,
            ec=380.0,
            ph=5.3,
            nitrogen=None,
            phosphorus=None,
            potassium=None,
        )
    )
    assert bad_outcome.ok is False
    assert bad_outcome.evaluation is None
    assert bad_outcome.error_message


def test_analyzer_ttl_cache_and_429_cooldown_guard_and_helium_body():
    """Verify TTL cache, HTTP 429 cooldown short-circuit (0 network calls), and gemini-helium thought/temperature handling."""
    reset_gemini_runtime_guards()
    try:
        # 1. TTL Cache hit + gemini-helium omits temperature & skips thought parts
        http_calls = []

        def ok_helium_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            http_calls.append((str(request.url), body))
            assert "temperature" not in body["generationConfig"]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "internal chain of thought", "thought": True},
                                    {"text": json.dumps(_sample_gemini_json())},
                                ]
                            }
                        }
                    ]
                },
            )

        helium_analyzer = GeminiSoilAnalyzer(
            api_key="secret-test-key",
            primary_model="gemini-helium",
            fallback_model="gemini-2.5-flash",
            timeout_seconds=10.0,
            transport=httpx.MockTransport(ok_helium_handler),
        )
        inp_a = GeminiSoilInput(
            moisture=21.4, temperature=30.6, ec=87.0, ph=5.6,
            latitude=10.88, longitude=106.751,
            target_crop_id="durian", growth_stage="seedling",
            measured_at="2026-12-28T01:00:00Z",
        )
        inp_a_same = GeminiSoilInput(
            moisture=21.4, temperature=30.6, ec=87.0, ph=5.6,
            latitude=10.88, longitude=106.751,
            target_crop_id="durian", growth_stage="seedling",
            measured_at="2026-12-28T01:05:00Z",  # different timestamp -> still hits cache
        )
        out1 = helium_analyzer.analyze(inp_a)
        out2 = helium_analyzer.analyze(inp_a_same)
        assert out1.ok is True and out1.from_cache is False and out1.model_used == "gemini-helium"
        assert out2.ok is True and out2.from_cache is True and out2.latency_ms == 0
        assert len(http_calls) == 1

        # 2. HTTP 429 activates global cooldown and short-circuits subsequent requests with 0 network calls
        rl_calls = []

        def rate_limit_handler(request: httpx.Request) -> httpx.Response:
            rl_calls.append(str(request.url))
            return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"message": "Quota exceeded"}})

        rl_analyzer = GeminiSoilAnalyzer(
            api_key="secret-test-key",
            primary_model="gemini-3-flash-preview",
            fallback_model="gemini-2.5-flash",
            timeout_seconds=10.0,
            transport=httpx.MockTransport(rate_limit_handler),
        )
        inp_b = GeminiSoilInput(moisture=38.7, temperature=26.7, ec=853.0, ph=6.3, latitude=10.88, longitude=106.751)
        inp_c = GeminiSoilInput(moisture=35.0, temperature=25.0, ec=400.0, ph=6.0, latitude=10.04, longitude=105.78)
        r1 = rl_analyzer.analyze(inp_b)
        r2 = rl_analyzer.analyze(inp_c)
        assert r1.ok is False and r1.rate_limited is True
        assert r2.ok is False and r2.rate_limited is True and r2.latency_ms == 0
        assert "soil ai v2" in (r2.error_message or "").lower()
        assert len(rl_calls) == 1  # Second call short-circuited without hitting network
        assert get_gemini_rate_limit_remaining_seconds() > 0.0
    finally:
        reset_gemini_runtime_guards()
