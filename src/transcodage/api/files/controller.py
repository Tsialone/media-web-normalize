from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import FileResponse as FastAPIFileResponse
from starlette.concurrency import run_in_threadpool

from transcodage.api.common import (
    get_current_user,
    get_file_service,
    get_file_specifications_service,
)
from transcodage.api.files.schemas import (
    FileChunkUploadResponse,
    FileListResponse,
    FileResponse,
    FileUploadInitRequest,
)
from transcodage.api.files.spec_schemas import FileSpecificationsResponse
from transcodage.domain.files import FileRole, FileType
from transcodage.domain.users import User
from transcodage.services.files import FileService, FileSpecificationsService


class FilesController:
    """Adaptateur HTTP mince pour l'upload asynchrone et la gestion des fichiers (`/files`)."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/files", tags=["files"])
        self.router.add_api_route(
            "",
            self.init_upload,
            methods=["POST"],
            response_model=FileResponse,
            status_code=status.HTTP_201_CREATED,
        )
        self.router.add_api_route(
            "/{file_id}/chunks",
            self.upload_chunk_stream,
            methods=["PUT"],
            response_model=FileChunkUploadResponse,
        )
        self.router.add_api_route(
            "/{file_id}/commit",
            self.commit_upload,
            methods=["POST"],
            response_model=FileResponse,
        )
        self.router.add_api_route(
            "",
            self.list_files,
            methods=["GET"],
            response_model=FileListResponse,
        )
        self.router.add_api_route(
            "/{file_id}",
            self.get_file,
            methods=["GET"],
            response_model=FileResponse,
        )
        self.router.add_api_route(
            "/{file_id}/specifications",
            self.get_file_specifications,
            methods=["GET"],
            response_model=FileSpecificationsResponse,
        )
        self.router.add_api_route(
            "/{file_id}/download",
            self.download_file,
            methods=["GET"],
        )
        self.router.add_api_route(
            "/{file_id}",
            self.delete_file,
            methods=["DELETE"],
            status_code=status.HTTP_204_NO_CONTENT,
        )

    def init_upload(
        self,
        payload: FileUploadInitRequest,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FileResponse:
        """Initialise un fichier en phase `uploading` sans déclencher de transcodage."""
        created = file_service.init_upload(
            current_user,
            filename=payload.filename,
            file_type=payload.type,
            mime_type=payload.mime_type,
        )
        return FileResponse.from_domain(created)

    async def upload_chunk_stream(
        self,
        file_id: str,
        request: Request,
        offset: int | None = Query(default=None, ge=0),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FileChunkUploadResponse:
        """Streame directement les octets du socket vers `storage/files/`."""
        stored_file = await run_in_threadpool(
            file_service.prepare_owned_upload_target,
            current_user,
            file_id,
        )
        total_bytes = stored_file.size_bytes
        next_offset = offset
        received_any = False

        async for chunk in request.stream():
            if not chunk:
                continue
            received_any = True
            total_bytes = await run_in_threadpool(
                file_service.write_stream_chunk,
                stored_file,
                chunk,
                offset=next_offset,
                refresh_record=False,
            )
            next_offset = None

        if not received_any:
            total_bytes = await run_in_threadpool(
                file_service.write_stream_chunk,
                stored_file,
                b"",
                offset=next_offset,
                refresh_record=False,
            )

        updated = await run_in_threadpool(file_service.refresh_upload_bytes, file_id, total_bytes)
        return FileChunkUploadResponse(
            file_id=updated.file_id,
            status=updated.status,
            type=updated.file_type,
            received_bytes=updated.size_bytes,
        )

    def commit_upload(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FileResponse:
        """Finalise l'upload (`status=ready`), prêt pour analyse ou transcodage ultérieur."""
        committed = file_service.commit_upload(current_user, file_id=file_id)
        return FileResponse.from_domain(committed)

    def list_files(
        self,
        file_type: FileType | None = Query(default=None, alias="type"),
        role: FileRole | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FileListResponse:
        """Liste les fichiers possédés par l'utilisateur authentifié."""
        items = [
            FileResponse.from_domain(stored_file)
            for stored_file in file_service.list_user_files(
                current_user,
                file_type=file_type,
                role=role,
                limit=limit,
            )
        ]
        return FileListResponse(files=items, total=len(items))

    def get_file(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FileResponse:
        """Retourne les métadonnées d'un fichier possédé."""
        return FileResponse.from_domain(file_service.get_owned_file(current_user, file_id))

    async def get_file_specifications(
        self,
        file_id: str,
        lang: str | None = Query(default=None),
        full_health_check: bool = Query(default=False),
        cache: bool = Query(default=True),
        current_user: User = Depends(get_current_user),
        specs_service: FileSpecificationsService = Depends(get_file_specifications_service),
    ) -> FileSpecificationsResponse:
        """Retourne (et met en cache DB au premier appel) santé, profil, matrice et décision."""
        result = await run_in_threadpool(
            specs_service.get_or_compute,
            current_user,
            file_id=file_id,
            preferred_audio_lang=lang,
            full_health_check=full_health_check,
            use_cache=cache,
        )
        return FileSpecificationsResponse.from_result(result)

    def download_file(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> FastAPIFileResponse:
        """Télécharge ou streame (HTTP Range) un fichier prêt."""
        path, filename, mime_type = file_service.get_download_target(current_user, file_id)
        return FastAPIFileResponse(path=path, media_type=mime_type, filename=filename)

    def delete_file(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> Response:
        """Supprime un fichier possédé s'il n'est utilisé par aucun job actif."""
        file_service.delete_owned_file(current_user, file_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
