from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from transcodage.api.common import get_current_user, get_job_service
from transcodage.api.jobs.transcodes.schemas import (
    ChunkedUploadInitRequest,
    ChunkUploadResponse,
    JobCreateResponse,
    JobListResponse,
    JobStatusResponse,
)
from transcodage.domain.jobs import JobParameters
from transcodage.domain.users import User
from transcodage.services.jobs import JobService


class JobsController:
    """Adaptateur HTTP mince pour les routes `/jobs/transcodes/*`."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/jobs/transcodes", tags=["transcode-jobs"])
        self.router.add_api_route(
            "",
            self.init_chunked_upload,
            methods=["POST"],
            response_model=JobCreateResponse,
            status_code=status.HTTP_201_CREATED,
        )
        self.router.add_api_route(
            "/{job_id}/chunks",
            self.upload_chunk_stream,
            methods=["PUT"],
            response_model=ChunkUploadResponse,
        )
        self.router.add_api_route(
            "/{job_id}/commit",
            self.commit_chunked_upload,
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

    def init_chunked_upload(
        self,
        payload: ChunkedUploadInitRequest,
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> JobCreateResponse:
        """Initialise immédiatement un job `UPLOADING` avant envoi des morceaux."""
        params = JobParameters(
            preferred_audio_lang=payload.lang,
            processing_device=payload.device,
            ffmpeg_preset=payload.preset,
            video_crf=payload.crf,
            segment_minutes=payload.minutes,
            parts_spec=payload.parts,
        )
        created = job_service.init_chunked_upload(
            current_user,
            filename=payload.filename,
            parameters=params,
        )
        return JobCreateResponse.from_domain(created)

    async def upload_chunk_stream(
        self,
        job_id: str,
        request: Request,
        offset: int | None = Query(default=None, ge=0),
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> ChunkUploadResponse:
        """Streame directement les octets du socket vers le disque (zéro temp multipart)."""
        job = await run_in_threadpool(
            job_service.prepare_owned_upload_target,
            current_user,
            job_id,
        )
        total_bytes = job.input_size_bytes
        next_offset = offset
        received_any = False

        async for chunk in request.stream():
            if not chunk:
                continue
            received_any = True
            total_bytes = await run_in_threadpool(
                job_service.write_stream_chunk,
                job,
                chunk,
                offset=next_offset,
                refresh_record=False,
            )
            next_offset = None

        if not received_any:
            total_bytes = await run_in_threadpool(
                job_service.write_stream_chunk,
                job,
                b"",
                offset=next_offset,
                refresh_record=False,
            )

        updated = await run_in_threadpool(job_service.refresh_upload_bytes, job_id, total_bytes)
        return ChunkUploadResponse(
            job_id=updated.job_id,
            status=updated.status,
            received_bytes=updated.input_size_bytes,
            progress_label=updated.progress_label,
        )

    def commit_chunked_upload(
        self,
        job_id: str,
        current_user: User = Depends(get_current_user),
        job_service: JobService = Depends(get_job_service),
    ) -> JobCreateResponse:
        """Valide le fichier complet et démarre le transcodage en file (`202 Accepted`)."""
        committed = job_service.commit_chunked_upload(current_user, job_id=job_id)
        return JobCreateResponse.from_domain(committed)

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
