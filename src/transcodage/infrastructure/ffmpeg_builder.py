from __future__ import annotations

from pathlib import Path

from transcodage.config.settings import PipelineConfig
from transcodage.domain.decision import (
    AudioTransform,
    NormalizationAction,
    NormalizationPlan,
    VideoTransform,
)
from transcodage.domain.models import MediaProfile


class FFmpegCommandBuilder:
    """Construit des commandes FFmpeg déterministes adaptées aux ressources limitées."""

    def __init__(self, config: PipelineConfig) -> None:
        self._config = config

    @staticmethod
    def _parse_sar(raw_sar: str | None) -> float:
        if not raw_sar or ":" not in raw_sar:
            return 1.0
        num_str, den_str = raw_sar.split(":", maxsplit=1)
        try:
            num = float(num_str)
            den = float(den_str)
        except ValueError:
            return 1.0
        if num <= 0 or den <= 0:
            return 1.0
        return num / den

    def compute_target_dimensions(self, profile: MediaProfile) -> tuple[int, int]:
        """Calcule les dimensions paires finales <= 1080p sans upscale."""
        v = profile.video
        norm_rot = abs(v.rotation) % 360
        eff_w, eff_h = (v.height, v.width) if norm_rot in (90, 270) else (v.width, v.height)

        sar = self._parse_sar(v.sample_aspect_ratio)
        if abs(sar - 1.0) > 0.01:
            eff_w = max(2, int(round(eff_w * sar)))

        cr = self._config.web_criteria
        max_long = max(cr.max_width, cr.max_height)
        max_short = min(cr.max_width, cr.max_height)
        box_w, box_h = (max_long, max_short) if eff_w >= eff_h else (max_short, max_long)

        ratio = min(1.0, box_w / max(1, eff_w), box_h / max(1, eff_h))
        out_w = max(2, int(round(eff_w * ratio)) & ~1)
        out_h = max(2, int(round(eff_h * ratio)) & ~1)
        return out_w, out_h

    def compute_target_fps(self, profile: MediaProfile) -> float:
        """Retourne la cadence cible plafonnée à max_fps."""
        max_fps = self._config.web_criteria.max_fps
        source_fps = profile.video.fps if profile.video.fps > 0 else max_fps
        return min(source_fps, max_fps)

    @staticmethod
    def _format_fps(fps: float) -> str:
        rounded = round(fps)
        if abs(fps - rounded) < 0.01:
            return str(rounded)
        return f"{fps:.3f}"

    def _build_video_filter_chain(
        self,
        profile: MediaProfile,
        plan: NormalizationPlan,
        target_fps: float,
    ) -> str:
        transforms = set(plan.video_transforms)
        target_w, target_h = self.compute_target_dimensions(profile)

        stages: list[str] = []
        needs_scale = (
            bool(
                transforms
                & {
                    VideoTransform.DOWNSCALE_1080P,
                    VideoTransform.EVEN_DIMENSIONS,
                    VideoTransform.SQUARE_SAR,
                    VideoTransform.HDR_TONEMAP_TO_SDR,
                }
            )
            or profile.video.width != target_w
            or profile.video.height != target_h
        )
        if needs_scale:
            stages.append(f"scale={target_w}:{target_h}:flags=lanczos")

        # Downscale AVANT tone-mapping HDR -> SDR pour économiser CPU et RAM
        if VideoTransform.HDR_TONEMAP_TO_SDR in transforms:
            stages.extend(
                [
                    "zscale=t=linear:npl=100",
                    "format=gbrpf32le",
                    "zscale=p=bt709",
                    "tonemap=tonemap=hable:desat=0",
                    "zscale=t=bt709:m=bt709:r=tv",
                ]
            )

        if VideoTransform.ALPHA_COMPOSITE in transforms:
            stages.append(
                "split[fg][bg];[bg]drawbox=0:0:iw:ih:black:t=fill[b];[b][fg]overlay=shortest=1"
            )

        if VideoTransform.SQUARE_SAR in transforms or needs_scale:
            stages.append("setsar=1")

        if VideoTransform.CFR_CAP_30FPS in transforms:
            stages.append(f"fps=fps={self._format_fps(target_fps)}")

        stages.append("setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv")
        stages.append("format=yuv420p")
        return ",".join(stages)

    def build_args(
        self,
        *,
        input_path: Path,
        output_path: Path,
        profile: MediaProfile,
        plan: NormalizationPlan,
    ) -> list[str]:
        """Génère la liste d'arguments FFmpeg pour exécuter NormalizationPlan."""
        if plan.action in {NormalizationAction.REJECT, NormalizationAction.COPY_AS_IS}:
            raise ValueError(f"FFmpeg command is not applicable for action {plan.action.value}")

        video_index = (
            plan.selected_video_index
            if plan.selected_video_index is not None
            else profile.video.index
        )

        args: list[str] = [
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(input_path),
            "-map",
            f"0:{video_index}",
        ]

        audio_transforms = set(plan.audio_transforms)
        if AudioTransform.MUTE_AN not in audio_transforms and plan.selected_audio_index is not None:
            args.extend(["-map", f"0:{plan.selected_audio_index}"])

        args.extend(["-sn", "-dn"])

        if plan.requires_video_encode:
            target_fps = self.compute_target_fps(profile)
            gop_size = max(2, int(round(target_fps * 2)))
            vf_chain = self._build_video_filter_chain(profile, plan, target_fps)

            args.extend(
                [
                    "-vf",
                    vf_chain,
                    "-fps_mode",
                    "cfr",
                    "-c:v",
                    "libx264",
                    "-preset",
                    self._config.ffmpeg_preset,
                    "-crf",
                    str(self._config.video_crf),
                    "-maxrate",
                    f"{self._config.video_maxrate_kbps}k",
                    "-bufsize",
                    f"{self._config.video_bufsize_kbps}k",
                    "-profile:v",
                    "high",
                    "-level:v",
                    "4.1",
                    "-pix_fmt",
                    "yuv420p",
                    "-g",
                    str(gop_size),
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-colorspace",
                    "bt709",
                    "-color_range",
                    "tv",
                ]
            )
        else:
            args.extend(["-c:v", "copy"])

        if AudioTransform.MUTE_AN in audio_transforms or plan.selected_audio_index is None:
            args.append("-an")
        elif not plan.requires_audio_encode:
            args.extend(["-c:a", "copy"])
        else:
            args.extend(["-c:a", "aac", "-b:a", self._config.audio_bitrate])
            if AudioTransform.DOWNMIX_STEREO in audio_transforms:
                args.extend(["-ac", str(self._config.web_criteria.max_channels)])
            if AudioTransform.RESAMPLE_48K in audio_transforms:
                args.extend(["-ar", "48000"])

        if plan.strip_metadata:
            args.extend(["-map_metadata", "-1"])

        if (
            AudioTransform.MUTE_AN not in audio_transforms
            and plan.selected_audio_index is not None
            and plan.selected_audio_language
        ):
            args.extend(["-metadata:s:a:0", f"language={plan.selected_audio_language}"])

        if plan.requires_video_encode or plan.requires_audio_encode:
            args.extend(["-threads", str(self._config.ffmpeg_threads)])

        if plan.apply_faststart:
            args.extend(["-movflags", "+faststart"])

        args.append(str(output_path))
        return args

    @staticmethod
    def build_concat_args(
        *,
        concat_list_path: Path,
        output_path: Path,
    ) -> list[str]:
        """Génère la commande FFmpeg de concaténation sans ré-encodage avec faststart."""
        return [
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
