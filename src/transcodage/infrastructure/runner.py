from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import logging
import subprocess
import time
from typing import Protocol

from transcodage.domain.exceptions import CommandTimeoutError, TranscodeError

logger = logging.getLogger(__name__)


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

    def _execute(
        self,
        binary: str,
        args: Sequence[str],
        timeout_seconds: int | None,
    ) -> CommandResult:
        command = [binary, *args]
        started_at = time.monotonic()
        logger.debug("Executing %s (timeout=%ss)", binary, timeout_seconds)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            logger.error("Command '%s' timed out after %ss", binary, timeout_seconds)
            raise CommandTimeoutError(
                f"Command '{binary}' timed out after {timeout_seconds}s"
            ) from exc
        except OSError as exc:
            logger.error("Failed to execute media binary '%s': %s", binary, exc)
            raise TranscodeError(
                f"Failed to execute media binary '{binary}': {exc}"
            ) from exc

        elapsed = time.monotonic() - started_at
        if completed.returncode != 0:
            logger.warning(
                "Command '%s' exited with code %d in %.2fs",
                binary,
                completed.returncode,
                elapsed,
            )
        else:
            logger.debug("Command '%s' finished in %.2fs (rc=0)", binary, elapsed)

        return CommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffprobe via sous-processus avec timeout borné."""
        return self._execute(self._ffprobe_binary, args, timeout_seconds)

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Exécute ffmpeg via sous-processus avec timeout borné."""
        return self._execute(self._ffmpeg_binary, args, timeout_seconds)
