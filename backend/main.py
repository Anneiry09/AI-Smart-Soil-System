import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.core.database import Base, engine, init_all_databases
import app.modules.farms.models  # noqa: F401
import app.modules.telemetry.models  # noqa: F401
import app.modules.telemetry.session_models  # noqa: F401
import app.modules.soil_ai.models  # noqa: F401
from app.modules.telemetry.router import router as telemetry_router
from app.modules.telemetry.sessions_router import router as sessions_router
from app.modules.farms.router import router as farms_router
from app.modules.farms.actuators_router import router as actuators_router
from app.modules.geo_map.router import router as geo_map_router
from app.modules.samples.router import router as samples_router
from app.modules.recommendations.router import router as recommendations_router
from app.modules.recommendations.approvals_router import router as approvals_router
from app.modules.soil_ai.router import router as soil_ai_router
from app.modules.soil_ai.dashboard_router import router as dashboard_ai_router

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index.html")
BENTO_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index_ai_bento.html")
TRI_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "tri_dashboard.html")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "app", "static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_all_databases()
    print("\n" + "=" * 56)
    print("  AI Smart Soil System da san sang!")
    print("  -> Dashboard Chinh : http://127.0.0.1:8000")
    print("  -> Bento AI View   : http://127.0.0.1:8000/ai-dashboard")
    print("  -> Command Center  : http://127.0.0.1:8000/tri-dashboard")
    print("  -> API Docs        : http://127.0.0.1:8000/docs")
    print("=" * 56 + "\n")
    yield


app = FastAPI(
    title="AI Smart Soil System API",
    description="Hệ thống AIoT Giám sát, Phân tích AI (XGBoost/Random Forest/TreeSHAP) & Gợi ý Chăm sóc Cây trồng",
    version="2.2.0",
    lifespan=lifespan,
)

# Cấu hình CORS để Web Dashboard và Mobile App truy cập được
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Đăng ký đầy đủ router của cả main và dev-tri (không xung đột tiền tố)
app.include_router(telemetry_router, prefix="/api/v1")
app.include_router(sessions_router, prefix="/api/v1")
app.include_router(farms_router, prefix="/api/v1")
app.include_router(actuators_router, prefix="/api/v1")
app.include_router(geo_map_router, prefix="/api/v1")
app.include_router(samples_router, prefix="/api/v1")
app.include_router(recommendations_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(soil_ai_router, prefix="/api/v1")
app.include_router(dashboard_ai_router, prefix="/api/v1")


@app.get("/", tags=["Dashboard"], response_class=HTMLResponse)
def root_dashboard():
    """Trang chủ giao diện sáng Daylight Botanical 4 tab (mặc định của main)."""
    if os.path.exists(TEMPLATE_PATH):
        return FileResponse(TEMPLATE_PATH)
    return HTMLResponse("<h1>AI Smart Soil System</h1><p><a href='/docs'>Mở Swagger API Docs</a></p>")


@app.get("/ai-dashboard", tags=["Dashboard"], response_class=HTMLResponse)
def bento_ai_dashboard():
    """Giao diện Bento Dark Dashboard chuyên sâu cho lõi AI chẩn đoán đất."""
    if os.path.exists(BENTO_TEMPLATE_PATH):
        return FileResponse(BENTO_TEMPLATE_PATH)
    return root_dashboard()


@app.get("/tri-dashboard", tags=["Dashboard"], response_class=HTMLResponse)
def tri_command_center_dashboard():
    """Giao diện Command Center 8 phân hệ của dev-tri (Dual-DB, Mẫu đa môi trường & Bản đồ GPS Hotspot)."""
    if os.path.exists(TRI_TEMPLATE_PATH):
        return FileResponse(TRI_TEMPLATE_PATH)
    return root_dashboard()


@app.get("/api", tags=["General"])
def api_status():
    """Thông tin trạng thái API server."""
    return {
        "status": "online",
        "service": "AI Smart Soil System API",
        "version": "2.2.0",
        "modules": [
            "Telemetry Ingestion, Raw/Median & Multi-Storage",
            "Geospatial Map Engine (Convex Hull, Spherical Area, IDW)",
            "Multi-Environment Labeled Samples & Hotspot Mapping",
            "Soil AI Evaluation (XGBoost + TreeSHAP + Random Forest + Isolation Forest)",
            "Open-Meteo Weather Integration",
            "Bi-LSTM Forecasting & Soft Sensing",
            "Fuzzy Logic Actuator Control",
            "Human-in-the-Loop AI Agent Queue",
            "Farms, Zones & ESP32 HTTP Polling Control",
        ],
        "docs_url": "/docs",
    }


@app.get("/health", tags=["General"])
def health_check():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
