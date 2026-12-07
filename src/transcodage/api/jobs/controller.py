from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from transcodage.api.common import get_current_user, get_job_service
from transcodage.api.jobs.schemas import JobCreateResponse, JobListResponse, JobStatusResponse
from transcodage.domain.jobs import JobParameters
from transcodage.domain.users import User
from transcodage.services.jobs import JobService


class JobsController:
    """Adaptateur HTTP mince pour les routes `/jobs/*`."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/jobs", tags=["jobs"])
        self.router.add_api_route(
            "",
            self.submit_job,
            methods=["POST"],
            response_model=JobCreateResponse,
            status_code=status.HTTP_202_ACCEPTED,
        )
        self.router.add_api_route(
            "",
            self.list_jobs,
            methods=["GET"],
            response_model=JobListResponse,
        )
        self.router.add_api_route(
            "/{job_id}",
            self.get_job_status,
            methods=["GET"],
            response_model=JobStatusResponse,
        )
        self.router.add_api_route(
            "/{job_id}/download",
            self.download_job_output,
            methods=["GET"],
        )
        self.router.add_api_route(
            "/{job_id}",
            self.delete_job,
            methods=["DELETE"],
            status_code=status.HTTP_204_NO_CONTENT,
        )

    async def submit_job(
        self,
        file: UploadFile = File(...),
        lang: str | None = Form(default=None),
        device: str = Form(default="cpu"),
        preset: str = Form(default="veryfast"),
        crf: int = Form(default=23, ge=0, le=51),
        minutes: int = Form(default=5, ge=1),
        parts: str | None = Form(default=None),
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> JobCreateResponse:
        """Soumet une vidéo multipart via `JobService`."""
        try:
            params = JobParameters(
                preferred_audio_lang=lang,
                processing_device=device,
                ffmpeg_preset=preset,
                video_crf=crf,
                segment_minutes=minutes,
                parts_spec=parts,
            )
            created = job_service.submit_upload(
                current_user,
                filename=file.filename or "upload.bin",
                stream=file.file,
                parameters=params,
            )
            return JobCreateResponse.from_domain(created)
        finally:
            await file.close()

    def list_jobs(
        self,
        limit: int = Query(default=50, ge=1, le=200),
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> JobListResponse:
        """Liste les jobs de l'utilisateur authentifié."""
        items = [
            JobStatusResponse.from_domain(job)
            for job in job_service.list_user_jobs(current_user, limit=limit)
        ]
        return JobListResponse(jobs=items, total=len(items))

    def get_job_status(
        self,
        job_id: str,
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> JobStatusResponse:
        """Retourne l'état d'un job possédé."""
        return JobStatusResponse.from_domain(job_service.get_owned_job(current_user, job_id))

    def download_job_output(
        self,
        job_id: str,
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> FileResponse:
        """Streame le MP4 final avec support HTTP Range."""
        output_path, download_name = job_service.get_download_target(current_user, job_id)
        return FileResponse(path=output_path, media_type="video/mp4", filename=download_name)

    def delete_job(
        self,
        job_id: str,
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> Response:
        """Supprime un job possédé et ses fichiers."""
        job_service.delete_owned_job(current_user, job_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
