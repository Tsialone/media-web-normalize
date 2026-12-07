from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CommandResult:
    """Résultat brut d'une commande système ffmpeg/ffprobe."""

    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    """Contrat d'exécution des outils média système (facilite l'isolation en tests)."""

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffprobe avec les arguments fournis et retourne le résultat."""
        ...

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffmpeg avec les arguments fournis et retourne le résultat."""
        ...


class SubprocessMediaRunner:
    """Implémentation système de CommandRunner via subprocess."""

    def __init__(
        self,
        ffmpeg_binary: str = "ffmpeg",
        ffprobe_binary: str = "ffprobe",
    ) -> None:
        self._ffmpeg_binary = ffmpeg_binary
        self._ffprobe_binary = ffprobe_binary

    @property
    def ffmpeg_binary(self) -> str:
        """Nom ou chemin du binaire ffmpeg."""
        return self._ffmpeg_binary

    @property
    def ffprobe_binary(self) -> str:
        """Nom ou chemin du binaire ffprobe."""
        return self._ffprobe_binary

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffprobe via sous-processus avec timeout borné."""
        raise NotImplementedError("Subprocess execution will be implemented in Sprint 1-2")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffmpeg via sous-processus avec timeout borné."""
        raise NotImplementedError("Subprocess execution will be implemented in Sprint 1-2")
