import math
import os
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

from app.core.config import settings
from app.core.database import engine, Base, SessionLocal
from app.modules.admin.router import router as admin_router
from app.modules.auth.router import router as auth_router
from app.modules.auth.service import seed_default_admin
from app.modules.devices.router import router as devices_router
from app.modules.telemetry.router import router as telemetry_router
from app.modules.telemetry.batches_router import router as batches_router
from app.modules.telemetry.sessions_router import router as sessions_router
from app.modules.farms.router import router as farms_router
from app.modules.geo_map.router import router as geo_map_router
from app.modules.recommendations.router import router as recommendations_router
from app.modules.soil_ai.router import router as soil_ai_router
from app.modules.soil_ai.v2_engine import SoilV2Engine
import app.modules.auth.models  # noqa: F401
import app.modules.farms.models  # noqa: F401
import app.modules.telemetry.models  # noqa: F401
import app.modules.telemetry.session_models  # noqa: F401
import app.modules.soil_ai.models  # noqa: F401

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index.html")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "app", "static")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Chỉ tự động tạo bảng khi bật AUTO_CREATE_TABLES=true (production dùng Alembic)
    if settings.AUTO_CREATE_TABLES:
        Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_default_admin(db)
    finally:
        db.close()
    # Fail-fast verify XGBoost 3.x runtime & .ubj model integrity on startup
    ai_engine = SoilV2Engine.get_instance()
    print("\n" + "=" * 54)
    print("  AI Smart Soil System da san sang!")
    print(f"  -> AI Runtime      : xgboost {ai_engine.xgboost_version} | {ai_engine.soil_model_version} | {ai_engine.crop_model_version}")
    print("  -> Dashboard Local : http://127.0.0.1:8000")
    print("  -> API Docs        : http://127.0.0.1:8000/docs")
    print("=" * 54 + "\n")
    yield

app = FastAPI(
    title="Hệ thống IOT phân tích tình hình của đất và gợi ý hướng chăm sóc cho cây trồng",
    description="API tiếp nhận dữ liệu cảm biến đất 7-in-1 thời gian thực từ ESP32 qua RS485 Modbus RTU",
    version="1.0.0",
    lifespan=lifespan
)


def _sanitize_validation_obj(obj):
    if isinstance(obj, float) and not math.isfinite(obj):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _sanitize_validation_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_validation_obj(v) for v in obj]
    return obj


@app.exception_handler(RequestValidationError)
async def _safe_validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(_sanitize_validation_obj(exc.errors()))},
    )

# Cấu hình CORS theo whitelist để Web Dashboard và Mobile App truy cập an toàn
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOW_ORIGINS,
    allow_credentials=("*" not in settings.CORS_ALLOW_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)

os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Đăng ký router auth, devices, admin, telemetry, recommendations và soil_ai
app.include_router(auth_router, prefix="/api/v1")
app.include_router(devices_router, prefix="/api/v1")
app.include_router(admin_router, prefix="/api/v1")
app.include_router(telemetry_router, prefix="/api/v1")
app.include_router(batches_router, prefix="/api/v1")
app.include_router(sessions_router, prefix="/api/v1")
app.include_router(farms_router, prefix="/api/v1")
app.include_router(geo_map_router, prefix="/api/v1")
app.include_router(recommendations_router, prefix="/api/v1")
app.include_router(soil_ai_router, prefix="/api/v1")

@app.get("/", tags=["Dashboard"], response_class=HTMLResponse)
def root_dashboard():
    """Trang chủ tổng quan giám sát chỉ số đất thời gian thực."""
    if os.path.exists(TEMPLATE_PATH):
        return FileResponse(TEMPLATE_PATH)
    return HTMLResponse("<h1>Hệ thống IOT phân tích tình hình của đất và gợi ý hướng chăm sóc cho cây trồng</h1><p><a href='/docs'>Mở Swagger API Docs</a></p>")

@app.get("/api", tags=["General"])
def api_status():
    """Thông tin trạng thái API server."""
    return {
        "status": "online",
        "service": "Hệ thống IOT phân tích tình hình của đất và gợi ý hướng chăm sóc cho cây trồng",
        "version": "1.0.0",
        "docs_url": "/docs"
    }

@app.get("/health", tags=["General"])
def health_check():
    ai_engine = SoilV2Engine.get_instance()
    return {
        "status": "healthy",
        "xgboost_version": ai_engine.xgboost_version,
        "ai_runtime_verified": ai_engine.runtime_verified,
        "models": {
            "soil_model": ai_engine.soil_model_version,
            "crop_model": ai_engine.crop_model_version,
        },
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
