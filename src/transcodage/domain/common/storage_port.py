from __future__ import annotations

from pathlib import Path
from typing import BinaryIO, Protocol


class StorageBackend(Protocol):
    """Port d'accès au stockage média (local aujourd'hui, extensible S3/R2 plus tard)."""

    def save_upload(self, job_id: str, filename: str, stream: BinaryIO) -> tuple[Path, int]:
        """Écrit un flux uploadé par morceaux et retourne (chemin, taille_octets)."""
        ...

    def prepare_upload_target(self, job_id: str, filename: str) -> Path:
        """Prépare le fichier cible d'un upload par morceaux ou stream brut."""
        ...

    def append_upload_chunk(
        self,
        dest_path: Path,
        data: bytes,
        *,
        expected_offset: int | None = None,
    ) -> int:
        """Ajoute un bloc binaire avec contrôle d'offset et de taille maximale."""
        ...

    def finalize_upload(self, dest_path: Path) -> tuple[Path, int]:
        """Valide qu'un fichier uploadé existe et n'est pas vide."""
        ...

    def output_path_for(self, job_id: str, filename: str) -> Path:
        """Retourne le chemin cible de sortie MP4 pour ce job."""
        ...

    def delete_input_dir(self, job_id: str) -> None:
        """Supprime le répertoire d'entrée temporaire d'un job."""
        ...

    def delete_job_files(self, job_id: str, output_path: Path | None = None) -> None:
        """Supprime l'entrée et le fichier de sortie associés à un job."""
        ...
