from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil
from types import TracebackType
from typing import TYPE_CHECKING
import uuid

if TYPE_CHECKING:
    from transcodage.config.settings import PipelineConfig

logger = logging.getLogger(__name__)
_UNSAFE_FOLDER_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


class Workspace:
    """Isolated temporary workspace for a video job."""

    def __init__(self, root_dir: Path, job_id: str | None = None) -> None:
        self._root_dir = Path(root_dir)
        self._job_id = job_id or uuid.uuid4().hex
        self._job_dir = self._root_dir / self._job_id

    @classmethod
    def for_segments(cls, config: PipelineConfig, job_id: str | None = None) -> Workspace:
        """Create an isolated workspace under the default segments directory."""
        return cls(root_dir=config.default_segments_dir, job_id=job_id)

    @classmethod
    def for_video(
        cls,
        config: PipelineConfig,
        video_path: Path,
        job_id: str | None = None,
    ) -> Workspace:
        """Create a workspace named after the video filename."""
        if job_id:
            folder_name = job_id
        else:
            sanitized = _UNSAFE_FOLDER_CHARS_RE.sub("_", Path(video_path).stem).strip("._")
            folder_name = sanitized or "video"
        return cls(root_dir=config.default_segments_dir, job_id=folder_name)

    @property
    def job_id(self) -> str:
        """Unique job identifier associated with this workspace."""
        return self._job_id

    @property
    def job_dir(self) -> Path:
        """Path to the dedicated temporary directory for the job."""
        return self._job_dir

    def prepare(self) -> Path:
        """Create the temporary job directory on disk."""
        self._job_dir.mkdir(parents=True, exist_ok=True)
        logger.debug("Prepared workspace directory: %s", self._job_dir)
        return self._job_dir

    def segment_pattern(self, extension: str = ".mp4") -> Path:
        """Return the naming pattern for generated segments."""
        normalized_ext = extension if extension.startswith(".") else f".{extension}"
        return self._job_dir / f"segment_%04d{normalized_ext}"

    def path_for(self, filename: str) -> Path:
        """Build a safe path inside the job directory."""
        return self._job_dir / Path(filename).name

    def cleanup(self) -> None:
        """Remove the temporary directory and all its contents."""
        if self._job_dir.exists():
            shutil.rmtree(self._job_dir)
            logger.debug("Cleaned up workspace directory: %s", self._job_dir)

    def __enter__(self) -> Workspace:
        self.prepare()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.cleanup()
