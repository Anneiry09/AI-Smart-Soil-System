import os
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

from app.core.database import engine, Base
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
import app.modules.farms.models  # noqa: F401
import app.modules.telemetry.models  # noqa: F401
import app.modules.telemetry.session_models  # noqa: F401
import app.modules.samples.models  # noqa: F401
import app.modules.soil_ai.models  # noqa: F401

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index.html")
BENTO_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index_ai_bento.html")
TRI_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "tri_dashboard.html")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "app", "static")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Tự động tạo các bảng CSDL khi khởi động (nếu chưa có)
    Base.metadata.create_all(bind=engine)
    print("\n" + "=" * 54)
    print("  AI Smart Soil System da san sang!")
    print("  -> Dashboard Local : http://127.0.0.1:8000")
    print("  -> Command Center  : http://127.0.0.1:8000/tri-dashboard")
    print("  -> API Docs        : http://127.0.0.1:8000/docs")
    print("=" * 54 + "\n")
    yield

app = FastAPI(
    title="Hệ thống IOT phân tích tình hình của đất và gợi ý hướng chăm sóc cho cây trồng",
    description="API tiếp nhận dữ liệu cảm biến đất 7-in-1 thời gian thực từ ESP32 qua RS485 Modbus RTU",
    version="1.0.0",
    lifespan=lifespan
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

# Đăng ký router gốc của main (giữ nguyên 100%)
app.include_router(telemetry_router, prefix="/api/v1")
app.include_router(sessions_router, prefix="/api/v1")
app.include_router(farms_router, prefix="/api/v1")
app.include_router(geo_map_router, prefix="/api/v1")
app.include_router(recommendations_router, prefix="/api/v1")
app.include_router(soil_ai_router, prefix="/api/v1")

# Đăng ký router tính năng mở rộng của dev-tri (chạy độc lập trên PostgreSQL, không đụng router cũ)
app.include_router(samples_router, prefix="/api/v1")
app.include_router(actuators_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(dashboard_ai_router, prefix="/api/v1")

@app.get("/", tags=["Dashboard"], response_class=HTMLResponse)
def root_dashboard():
    """Trang chủ tổng quan giám sát chỉ số đất thời gian thực."""
    if os.path.exists(TEMPLATE_PATH):
        return FileResponse(TEMPLATE_PATH)
    return HTMLResponse("<h1>Hệ thống IOT phân tích tình hình của đất và gợi ý hướng chăm sóc cho cây trồng</h1><p><a href='/docs'>Mở Swagger API Docs</a></p>")

@app.get("/ai-dashboard", tags=["Dashboard"], response_class=HTMLResponse)
def bento_ai_dashboard():
    """Giao diện Bento Dark Dashboard chuyên sâu cho lõi AI chẩn đoán đất."""
    if os.path.exists(BENTO_TEMPLATE_PATH):
        return FileResponse(BENTO_TEMPLATE_PATH)
    return root_dashboard()

@app.get("/tri-dashboard", tags=["Dashboard"], response_class=HTMLResponse)
def tri_command_center_dashboard():
    """Giao diện mở rộng Command Center của dev-tri (Mẫu đa môi trường & Bản đồ GPS Hotspot)."""
    if os.path.exists(TRI_TEMPLATE_PATH):
        return FileResponse(TRI_TEMPLATE_PATH)
    return root_dashboard()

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
    return {"status": "healthy"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
