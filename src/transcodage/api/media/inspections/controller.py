from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from starlette.concurrency import run_in_threadpool

from transcodage.api.common import get_current_user, get_inspection_service
from transcodage.api.media.inspections.schemas import (
    HealthReportResponse,
    MediaInspectionResponse,
)
from transcodage.domain.users import User
from transcodage.services.media import MediaInspectionService


class MediaInspectionsController:
    """Adaptateur HTTP mince exposant santé, profil, matrice Web et décision."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/media/inspections", tags=["media-inspections"])
        self.router.add_api_route(
            "",
            self.inspect_uploaded_media,
            methods=["POST"],
            response_model=MediaInspectionResponse,
        )
        self.router.add_api_route(
            "/health",
            self.check_uploaded_health,
            methods=["POST"],
            response_model=HealthReportResponse,
        )
        self.router.add_api_route(
            "/jobs/{job_id}",
            self.inspect_existing_job_media,
            methods=["POST"],
            response_model=MediaInspectionResponse,
        )

    async def inspect_uploaded_media(
        self,
        file: UploadFile = File(...),
        lang: str | None = Form(default=None),
        full_health_check: bool = Form(default=False),
        current_user: User = Depends(get_current_user),
        inspection_service: MediaInspectionService = Depends(get_inspection_service),
    ) -> MediaInspectionResponse:
        """Analyse complète (santé + profil + matrice Web + décision) d'un fichier uploadé."""
        try:
            outcome = await run_in_threadpool(
                inspection_service.inspect_uploaded_stream,
                current_user,
                filename=file.filename or "upload.bin",
                stream=file.file,
                preferred_audio_lang=lang,
                full_health_check=full_health_check,
            )
            return MediaInspectionResponse.from_outcome(outcome)
        finally:
            await file.close()

    async def check_uploaded_health(
        self,
        file: UploadFile = File(...),
        full_health_check: bool = Form(default=False),
        current_user: User = Depends(get_current_user),
        inspection_service: MediaInspectionService = Depends(get_inspection_service),
    ) -> HealthReportResponse:
        """Contrôle santé rapide (`check_health`) d'un média uploadé."""
        try:
            report = await run_in_threadpool(
                inspection_service.check_health_on_upload,
                current_user,
                filename=file.filename or "upload.bin",
                stream=file.file,
                full_health_check=full_health_check,
            )
            return HealthReportResponse.from_domain(report)
        finally:
            await file.close()

    async def inspect_existing_job_media(
        self,
        job_id: str,
        target: str = Query(default="auto"),
        lang: str | None = Query(default=None),
        full_health_check: bool = Query(default=False),
        current_user: User = Depends(get_current_user),
        inspection_service: MediaInspectionService = Depends(get_inspection_service),
    ) -> MediaInspectionResponse:
        """Inspecte la source ou la sortie MP4 d'un job existant (sans ré-upload)."""
        outcome = await run_in_threadpool(
            inspection_service.inspect_job_media,
            current_user,
            job_id=job_id,
            target=target,
            preferred_audio_lang=lang,
            full_health_check=full_health_check,
        )
        return MediaInspectionResponse.from_outcome(outcome)
