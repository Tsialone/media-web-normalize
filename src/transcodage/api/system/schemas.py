from __future__ import annotations

from pydantic import BaseModel


class HealthCheckResponse(BaseModel):
    """Santé globale du service API, FFmpeg et de la file."""

    status: str
    ffmpeg_available: bool
    ffprobe_available: bool
    worker_running: bool
    pending_jobs: int
    running_jobs: int
