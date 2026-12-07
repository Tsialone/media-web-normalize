from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
import time

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FFmpegProgress:
    """Instantané de progression émis par FFmpeg via -progress pipe:1."""

    out_time_seconds: float
    speed: float | None = None
    frame: int | None = None
    bitrate: str | None = None
    progress_state: str = "continue"


class LogProgressReporter:
    """Formate et émet une barre de progression bornée dans les logs."""

    def __init__(
        self,
        total_duration_seconds: float,
        *,
        label: str = "Normalisation",
        bar_width: int = 20,
        min_percent_step: float = 10.0,
        min_interval_seconds: float = 1.5,
        target_logger: logging.Logger | None = None,
        on_update: Callable[[float, str], None] | None = None,
        min_update_step: float = 2.0,
        min_update_interval: float = 1.5,
    ) -> None:
        self._total_duration = max(0.0, float(total_duration_seconds))
        self._label = label
        self._bar_width = max(5, bar_width)
        self._min_percent_step = max(1.0, min_percent_step)
        self._min_interval_seconds = max(0.0, min_interval_seconds)
        self._logger = target_logger or logger
        self._on_update = on_update
        self._min_update_step = max(0.5, min_update_step)
        self._min_update_interval = max(0.0, min_update_interval)
        self._last_logged_percent: float = -1.0
        self._last_logged_at: float = 0.0
        self._last_emitted_percent: float = -1.0
        self._last_emitted_at: float = 0.0
        self._completed: bool = False

    def format_bar(self, percent: float) -> str:
        """Construit une barre ASCII/Unicode [████░░░░] pour un pourcentage 0..100."""
        clamped = max(0.0, min(100.0, percent))
        filled = int(round((clamped / 100.0) * self._bar_width))
        empty = self._bar_width - filled
        return f"[{'█' * filled}{'░' * empty}]"

    def _compute_percent(self, progress: FFmpegProgress) -> float:
        if progress.progress_state == "end":
            return 100.0
        if self._total_duration <= 0:
            return 0.0
        raw = (progress.out_time_seconds / self._total_duration) * 100.0
        return max(0.0, min(99.9, raw))

    def _format_eta(self, progress: FFmpegProgress) -> str:
        if progress.progress_state == "end":
            return "0s"
        if self._total_duration <= 0 or progress.speed is None or progress.speed <= 0:
            return "?"
        remaining_media = max(0.0, self._total_duration - progress.out_time_seconds)
        eta_seconds = int(round(remaining_media / progress.speed))
        return f"{eta_seconds}s"

    def _maybe_emit_update(self, percent: float, now: float, *, is_end: bool) -> None:
        if self._on_update is None:
            return
        if not is_end and self._last_emitted_percent >= 0:
            percent_delta = percent - self._last_emitted_percent
            time_delta = now - self._last_emitted_at
            if percent_delta < self._min_update_step and time_delta < self._min_update_interval:
                return
        self._last_emitted_percent = percent
        self._last_emitted_at = now
        self._on_update(percent, self._label)

    def on_progress(self, progress: FFmpegProgress) -> None:
        """Reçoit un événement FFmpeg et journalise si le pas ou l'intervalle est atteint."""
        is_end = progress.progress_state == "end"
        if self._completed and is_end:
            return

        now = time.monotonic()
        percent = self._compute_percent(progress)
        self._maybe_emit_update(percent, now, is_end=is_end)

        if not is_end:
            if self._last_logged_percent >= 0:
                percent_delta = percent - self._last_logged_percent
                time_delta = now - self._last_logged_at
                if percent_delta < self._min_percent_step and time_delta < self._min_interval_seconds:
                    return
        else:
            self._completed = True

        self._last_logged_percent = percent
        self._last_logged_at = now

        bar = self.format_bar(percent)
        speed_txt = f"{progress.speed:.2f}x" if progress.speed is not None else "?"
        eta_txt = self._format_eta(progress)
        elapsed_media = (
            self._total_duration
            if is_end and self._total_duration > 0
            else min(progress.out_time_seconds, self._total_duration)
            if self._total_duration > 0
            else progress.out_time_seconds
        )

        if self._total_duration > 0:
            self._logger.info(
                "%s %s %5.1f%% (%.1fs / %.1fs | speed=%s | ETA=%s)",
                self._label,
                bar,
                percent,
                elapsed_media,
                self._total_duration,
                speed_txt,
                eta_txt,
            )
        else:
            self._logger.info(
                "%s %s %.1fs (speed=%s)",
                self._label,
                bar,
                elapsed_media,
                speed_txt,
            )
