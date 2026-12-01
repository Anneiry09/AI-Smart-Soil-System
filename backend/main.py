import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse

from app.core.database import Base, engine
import app.modules.telemetry.models  # noqa: F401
from app.modules.telemetry.router import router as telemetry_router
from app.modules.recommendations.router import router as recommendations_router
from app.modules.recommendations.approvals_router import router as approvals_router
from app.modules.soil_ai.router import router as soil_ai_router
from app.modules.soil_ai.dashboard_router import router as dashboard_ai_router
from app.modules.farms.router import router as farms_router

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index.html")
BENTO_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "app", "templates", "index_ai_bento.html")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Tự động tạo các bảng CSDL khi khởi động (nếu chưa có)
    Base.metadata.create_all(bind=engine)
    print("\n" + "=" * 54)
    print("  AI Smart Soil System da san sang!")
    print("  -> Dashboard Local : http://127.0.0.1:8000")
    print("  -> Bento AI View   : http://127.0.0.1:8000/ai-dashboard")
    print("  -> API Docs        : http://127.0.0.1:8000/docs")
    print("=" * 54 + "\n")
    yield


app = FastAPI(
    title="AI Smart Soil System API",
    description="Hệ thống AIoT Giám sát, Phân tích AI (XGBoost/Random Forest/TreeSHAP) & Gợi ý Chăm sóc Cây trồng",
    version="2.1.0",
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

# Đăng ký đầy đủ router của cả main (lõi AI thực tế) và dev-tri (7 phân hệ & đa kho lưu trữ)
app.include_router(telemetry_router, prefix="/api/v1")
app.include_router(recommendations_router, prefix="/api/v1")
app.include_router(soil_ai_router, prefix="/api/v1")
app.include_router(dashboard_ai_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(farms_router, prefix="/api/v1")


@app.get("/", tags=["Dashboard"], response_class=HTMLResponse)
def root_dashboard():
    """Trang chủ bảng điều khiển toàn diện 7 phân hệ AIoT."""
    if os.path.exists(TEMPLATE_PATH):
        return FileResponse(TEMPLATE_PATH)
    return HTMLResponse("<h1>AI Smart Soil System</h1><p><a href='/docs'>Mở Swagger API Docs</a></p>")


@app.get("/ai-dashboard", tags=["Dashboard"], response_class=HTMLResponse)
def bento_ai_dashboard():
    """Giao diện Bento Dark Dashboard chuyên sâu cho lõi AI chẩn đoán đất."""
    if os.path.exists(BENTO_TEMPLATE_PATH):
        return FileResponse(BENTO_TEMPLATE_PATH)
    return root_dashboard()


@app.get("/api", tags=["General"])
def api_status():
    """Thông tin trạng thái API server."""
    return {
        "status": "online",
        "service": "AI Smart Soil System API",
        "version": "2.1.0",
        "modules": [
            "Telemetry Ingestion & Multi-Storage",
            "Soil AI Evaluation (XGBoost + TreeSHAP + Random Forest + Isolation Forest)",
            "Open-Meteo Weather Integration",
            "Bi-LSTM Forecasting & Soft Sensing",
            "Fuzzy Logic Actuator Control",
            "Human-in-the-Loop AI Agent Queue",
            "Multi-Node & Crop Configuration",
        ],
        "docs_url": "/docs",
    }


@app.get("/health", tags=["General"])
def health_check():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
