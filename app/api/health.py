from flask import Blueprint, jsonify
from app.services.job_service import JobService
from app.core.config import settings
from services.whisper_service.client import WhisperClient
from services.video_gateway.gateway import VideoGenerationGateway
from services.video_gateway.video_failover_router import _SHARED_QUOTA_AUTHED, _SHARED_QUOTA_ANON

health_bp = Blueprint("health", __name__)


@health_bp.route("/health", methods=["GET"])
@health_bp.route("/api/status", methods=["GET"])
@health_bp.route("/status", methods=["GET"])
def health():
    """
    Health check returning shape expected by dashboard & monitoring.
    """
    try:
        job_service = JobService()
        stats = job_service.get_stats()
    except Exception:
        stats = {}
    
    zerogpu_quota = None
    if settings.VIDEO_BACKEND == "REAL_REMOTE":
        zerogpu_quota = (
            _SHARED_QUOTA_AUTHED.snapshot()
            if settings.HF_TOKEN
            else _SHARED_QUOTA_ANON.snapshot()
        )

    return jsonify({
        "status": "ok",
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
        "jobs": stats.get("jobs", 0),
        "running": stats.get("running", 0),
        "complete": stats.get("complete", 0),
        "queued": stats.get("queued", 0),
        "video_backend": settings.VIDEO_BACKEND,
        "zerogpu_quota": zerogpu_quota,
    })


@health_bp.route("/health/live", methods=["GET"])
def liveness():
    """Container liveness probe."""
    return jsonify({"status": "live", "timestamp": int(__import__("time").time())})


@health_bp.route("/health/ready", methods=["GET"])
def readiness():
    """Container readiness probe checking DB and active ML dependencies (<=500ms)."""
    job_service = JobService()
    try:
        # Check SQLite
        job_service.get_stats()
        db_ok = True
    except Exception:
        db_ok = False

    if settings.VIDEO_BACKEND == "MOCK":
        video_status = {
            "status": "mocked",
            "backend": "MOCK",
            "active": False,
            "is_mock": True,
            "message": "Mock video backend active (no GPU inference).",
        }
    else:
        video_gateway = VideoGenerationGateway()
        raw_status = video_gateway.get_status()
        video_status = {
            **raw_status,
            "active": raw_status.get("status") in ("GPU_AVAILABLE", "available") and not raw_status.get("is_mock", False),
        }

    # Skip probing optional Whisper BentoML HTTP service in LOW_MEMORY_MODE or MOCK mode
    if settings.LOW_MEMORY_MODE or settings.VIDEO_BACKEND == "MOCK":
        whisper_status = {
            "status": "skipped",
            "active": False,
            "mode": "heuristic_alignment" if settings.LOW_MEMORY_MODE else "mock",
        }
    else:
        whisper_client = WhisperClient()
        whisper_healthy = whisper_client.is_service_healthy(timeout=0.5)
        if whisper_healthy:
            whisper_status = {"status": "connected", "active": True, "mode": "bentoml"}
        elif settings.WHISPER_LOCAL_FALLBACK:
            whisper_status = {"status": "fallback", "active": False, "mode": "local_faster_whisper"}
        else:
            whisper_status = {"status": "unavailable", "active": False, "mode": "none"}

    is_ready = db_ok
    status_code = 200 if is_ready else 503

    return jsonify({
        "status": "ready" if is_ready else "not_ready",
        "database": "connected" if db_ok else "error",
        "celery_mode": "eager" if settings.CELERY_ALWAYS_EAGER else "broker",
        "low_memory_mode": settings.LOW_MEMORY_MODE,
        "video_gateway": video_status,
        "whisper_service": whisper_status,
    }), status_code
