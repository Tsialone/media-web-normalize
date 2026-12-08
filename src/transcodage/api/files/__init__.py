"""Adaptateur HTTP du domaine `files`."""

from transcodage.api.files.controller import FilesController
from transcodage.api.files.schemas import (
    FileChunkUploadResponse,
    FileListResponse,
    FileResponse,
    FileUploadInitRequest,
)
from transcodage.api.files.spec_schemas import (
    CompatibilityMatrixResponse,
    FileSpecificationsResponse,
    HealthReportResponse,
    MediaProfileResponse,
    NormalizationPlanResponse,
)

__all__ = [
    "CompatibilityMatrixResponse",
    "FileChunkUploadResponse",
    "FileListResponse",
    "FileResponse",
    "FileSpecificationsResponse",
    "FileUploadInitRequest",
    "FilesController",
    "HealthReportResponse",
    "MediaProfileResponse",
    "NormalizationPlanResponse",
]
