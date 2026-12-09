from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends

from transcodage.api.common import AppContainer, HttpResponse, get_container, get_job_service
from transcodage.api.system.schemas import HealthCheckResponse
from transcodage.domain.jobs import JobStatus
from transcodage.services.jobs import JobService


class SystemController:
    """Adaptateur HTTP mince pour les endpoints techniques (`/health`)."""

    def __init__(self) -> None:
        self.router = APIRouter(tags=["system"])
        self.router.add_api_route(
            "/health",
            self.health_check,
            methods=["GET"],
            response_model=HttpResponse[HealthCheckResponse],
        )

    def health_check(
        self,
        container: AppContainer = Depends(get_container),
        job_service: JobService = Depends(get_job_service),
    ) -> HttpResponse[HealthCheckResponse]:
        """Retourne la santé du worker, FFmpeg et la profondeur de file."""
        counts = job_service.queue_metrics()
        ffmpeg_ok = shutil.which(container.config.ffmpeg_binary) is not None
        ffprobe_ok = shutil.which(container.config.ffprobe_binary) is not None
        is_healthy = ffmpeg_ok and ffprobe_ok and container.worker.is_running
        return HttpResponse.ok(
            HealthCheckResponse(
                status="ok" if is_healthy else "degraded",
                ffmpeg_available=ffmpeg_ok,
                ffprobe_available=ffprobe_ok,
                worker_running=container.worker.is_running,
                pending_jobs=counts[JobStatus.PENDING],
                running_jobs=counts[JobStatus.RUNNING],
            ),
            message="Service healthy" if is_healthy else "Service degraded",
        )
