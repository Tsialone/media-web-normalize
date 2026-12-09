from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse as FastAPIFileResponse
from fastapi_filter import FilterDepends
from fastapi_pagination import Params
from starlette.concurrency import run_in_threadpool

from transcodage.api.common import (
    HttpResponse,
    get_current_user,
    get_file_service,
    get_file_specifications_service,
)
from transcodage.api.files.schemas import (
    FileChunkUploadResponse,
    FileResponse,
    FileStatusHistoryResponse,
    FileUploadInitRequest,
)
from transcodage.api.files.spec_schemas import FileSpecificationsResponse
from transcodage.domain.files import FileType
from transcodage.domain.users import User
from transcodage.infrastructure.persistence import FileFilter
from transcodage.services.files import FileService, FileSpecificationsService


class FilesController:
    """Adaptateur HTTP mince pour l'upload asynchrone et la gestion des fichiers (`/files`)."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/files", tags=["files"])
        self.router.add_api_route(
            "",
            self.init_upload,
            methods=["POST"],
            response_model=HttpResponse[FileResponse],
            status_code=status.HTTP_201_CREATED,
        )
        self.router.add_api_route(
            "/{file_id}/chunks",
            self.upload_chunk_stream,
            methods=["PUT"],
            response_model=HttpResponse[FileChunkUploadResponse],
        )
        self.router.add_api_route(
            "/{file_id}/commit",
            self.commit_upload,
            methods=["POST"],
            response_model=HttpResponse[FileResponse],
        )
        self.router.add_api_route(
            "",
            self.list_files,
            methods=["GET"],
            response_model=HttpResponse[list[FileResponse]],
        )
        self.router.add_api_route(
            "/{file_id}",
            self.get_file,
            methods=["GET"],
            response_model=HttpResponse[FileResponse],
        )
        self.router.add_api_route(
            "/{file_id}/statuses",
            self.list_file_statuses,
            methods=["GET"],
            response_model=HttpResponse[list[FileStatusHistoryResponse]],
        )
        self.router.add_api_route(
            "/{file_id}/specifications",
            self.get_file_specifications,
            methods=["GET"],
            response_model=HttpResponse[FileSpecificationsResponse],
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
            response_model=HttpResponse[None],
            status_code=status.HTTP_200_OK,
        )

    def init_upload(
        self,
        payload: FileUploadInitRequest,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[FileResponse]:
        """Initialise un fichier en phase `uploading` sans déclencher de transcodage."""
        created = file_service.init_upload(
            current_user,
            filename=payload.filename,
            file_type=payload.type,
            mime_type=payload.mime_type,
        )
        return HttpResponse.ok(
            FileResponse.from_domain(created),
            message="Upload initialized",
            code=status.HTTP_201_CREATED,
        )

    async def upload_chunk_stream(
        self,
        file_id: str,
        request: Request,
        offset: int | None = Query(default=None, ge=0),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[FileChunkUploadResponse]:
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
        return HttpResponse.ok(
            FileChunkUploadResponse(
                file_id=updated.file_id,
                status=updated.status,
                type=updated.file_type,
                received_bytes=updated.size_bytes,
            ),
            message="Chunk uploaded",
        )

    def commit_upload(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[FileResponse]:
        """Finalise l'upload (`status=ready`), prêt pour analyse ou transcodage ultérieur."""
        committed = file_service.commit_upload(current_user, file_id=file_id)
        return HttpResponse.ok(
            FileResponse.from_domain(committed),
            message="Upload committed",
        )

    def list_files(
        self,
        file_filter: FileFilter = FilterDepends(FileFilter),
        legacy_type: FileType | None = Query(default=None, alias="type"),
        paginated: bool = Query(default=True),
        params: Params = Depends(),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[list[FileResponse]]:
        """Liste, filtre et pagine (si `paginated=true`) les fichiers possédés."""
        if legacy_type is not None and file_filter.file_type is None:
            file_filter.file_type = legacy_type
        result = file_service.list_user_files_paginated(
            current_user,
            file_filter=file_filter,
            page=params.page,
            size=params.size,
            paginated=paginated,
        )
        items = [FileResponse.from_domain(stored_file) for stored_file in result.items]
        if not paginated:
            return HttpResponse.ok(items, message="Files retrieved")
        return HttpResponse.paginated(
            items,
            page=result.page,
            size=result.size,
            total=result.total,
            pages=result.pages,
            message="Files retrieved",
        )

    def get_file(
        self,
        file_id: str,
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[FileResponse]:
        """Retourne les métadonnées d'un fichier possédé."""
        return HttpResponse.ok(
            FileResponse.from_domain(file_service.get_owned_file(current_user, file_id)),
            message="File retrieved",
        )

    def list_file_statuses(
        self,
        file_id: str,
        paginated: bool = Query(default=True),
        params: Params = Depends(),
        current_user: User = Depends(get_current_user),
        file_service: FileService = Depends(get_file_service),
    ) -> HttpResponse[list[FileStatusHistoryResponse]]:
        """Retourne l'historique des statuts d'un fichier (`file_statuses`)."""
        result = file_service.list_file_statuses_paginated(
            current_user,
            file_id=file_id,
            page=params.page,
            size=params.size,
            paginated=paginated,
        )
        items = [FileStatusHistoryResponse.from_domain(entry) for entry in result.items]
        if not paginated:
            return HttpResponse.ok(items, message="File statuses retrieved")
        return HttpResponse.paginated(
            items,
            page=result.page,
            size=result.size,
            total=result.total,
            pages=result.pages,
            message="File statuses retrieved",
        )

    async def get_file_specifications(
        self,
        file_id: str,
        lang: str | None = Query(default=None),
        full_health_check: bool = Query(default=False),
        cache: bool = Query(default=True),
        current_user: User = Depends(get_current_user),
        specs_service: FileSpecificationsService = Depends(get_file_specifications_service),
    ) -> HttpResponse[FileSpecificationsResponse]:
        """Retourne (et met en cache DB au premier appel) santé, profil, matrice et décision."""
        result = await run_in_threadpool(
            specs_service.get_or_compute,
            current_user,
            file_id=file_id,
            preferred_audio_lang=lang,
            full_health_check=full_health_check,
            use_cache=cache,
        )
        return HttpResponse.ok(
            FileSpecificationsResponse.from_result(result),
            message="File specifications retrieved",
        )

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
    ) -> HttpResponse[None]:
        """Supprime un fichier possédé s'il n'est utilisé par aucun job actif."""
        file_service.delete_owned_file(current_user, file_id)
        return HttpResponse.ok(message="File deleted", code=status.HTTP_200_OK)
