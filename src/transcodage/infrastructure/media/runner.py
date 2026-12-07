from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import logging
import subprocess
import threading
import time
from typing import Protocol

from transcodage.domain.common.exceptions import CommandTimeoutError, TranscodeError
from transcodage.infrastructure.media.progress import FFmpegProgress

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

    @staticmethod
    def _parse_progress_block(block: dict[str, str]) -> FFmpegProgress:
        out_time_seconds = 0.0
        if "out_time_us" in block:
            try:
                out_time_seconds = max(0.0, int(block["out_time_us"]) / 1_000_000.0)
            except ValueError:
                pass
        elif "out_time_ms" in block:
            try:
                out_time_seconds = max(0.0, int(block["out_time_ms"]) / 1_000_000.0)
            except ValueError:
                pass

        speed: float | None = None
        raw_speed = block.get("speed", "").strip()
        if raw_speed and raw_speed != "N/A":
            try:
                speed = float(raw_speed.rstrip("x"))
            except ValueError:
                speed = None

        frame: int | None = None
        if "frame" in block:
            try:
                frame = int(block["frame"])
            except ValueError:
                frame = None

        bitrate = block.get("bitrate", "").strip() or None
        state = block.get("progress", "continue").strip() or "continue"

        return FFmpegProgress(
            out_time_seconds=out_time_seconds,
            speed=speed,
            frame=frame,
            bitrate=bitrate,
            progress_state=state,
        )

    def run_ffmpeg_with_progress(
        self,
        args: Sequence[str],
        *,
        timeout_seconds: int | None = None,
        on_progress: Callable[[FFmpegProgress], None] | None = None,
    ) -> CommandResult:
        """Exécute ffmpeg en streamant la progression (-progress pipe:1) avec timeout."""
        if on_progress is None:
            return self.run_ffmpeg(args, timeout_seconds=timeout_seconds)

        command = [self._ffmpeg_binary, "-progress", "pipe:1", "-nostats", *args]
        started_at = time.monotonic()
        logger.debug("Executing %s with progress stream (timeout=%ss)", self._ffmpeg_binary, timeout_seconds)

        try:
            with subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            ) as proc:
                stderr_chunks: list[str] = []

                def _drain_stderr() -> None:
                    if proc.stderr is not None:
                        stderr_chunks.append(proc.stderr.read())

                stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
                stderr_thread.start()

                timed_out = threading.Event()
                timer: threading.Timer | None = None
                if timeout_seconds is not None and timeout_seconds > 0:
                    def _kill_on_timeout() -> None:
                        timed_out.set()
                        proc.kill()

                    timer = threading.Timer(timeout_seconds, _kill_on_timeout)
                    timer.daemon = True
                    timer.start()

                block: dict[str, str] = {}
                try:
                    if proc.stdout is not None:
                        for raw_line in proc.stdout:
                            line = raw_line.strip()
                            if "=" not in line:
                                continue
                            key, value = line.split("=", maxsplit=1)
                            block[key.strip()] = value.strip()
                            if key.strip() == "progress":
                                on_progress(self._parse_progress_block(block))
                                block.clear()
                finally:
                    if timer is not None:
                        timer.cancel()
                    stderr_thread.join(timeout=2.0)
                    returncode = proc.wait()
        except OSError as exc:
            logger.error("Failed to execute media binary '%s': %s", self._ffmpeg_binary, exc)
            raise TranscodeError(
                f"Failed to execute media binary '{self._ffmpeg_binary}': {exc}"
            ) from exc

        if timed_out.is_set():
            logger.error(
                "Command '%s' timed out after %ss",
                self._ffmpeg_binary,
                timeout_seconds,
            )
            raise CommandTimeoutError(
                f"Command '{self._ffmpeg_binary}' timed out after {timeout_seconds}s"
            )

        elapsed = time.monotonic() - started_at
        stderr_text = "".join(stderr_chunks)
        if returncode != 0:
            logger.warning(
                "Command '%s' exited with code %d in %.2fs",
                self._ffmpeg_binary,
                returncode,
                elapsed,
            )
        else:
            logger.debug("Command '%s' finished in %.2fs (rc=0)", self._ffmpeg_binary, elapsed)

        return CommandResult(returncode=returncode, stdout="", stderr=stderr_text)
