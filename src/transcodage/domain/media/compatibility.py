from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
from pathlib import Path

from transcodage.config.settings import WebCompatibilityCriteria
from transcodage.domain.media.models import AudioStreamInfo, MediaProfile

logger = logging.getLogger(__name__)


class RequirementSeverity(str, Enum):
    """Criticité d'un critère de la matrice de compatibilité Web."""

    REQUIRED = "required"
    RECOMMENDED = "recommended"


class RequirementStatus(str, Enum):
    """État d'un critère vérifié (case cochée)."""

    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


class CompatibilityLevel(str, Enum):
    """Niveau global de compatibilité Web déduit de la matrice."""

    FULL = "full"
    PARTIAL = "partial"
    INCOMPATIBLE = "incompatible"


@dataclass(frozen=True)
class RequirementCheck:
    """Résultat unitaire d'une case de la matrice de compatibilité Web."""

    key: str
    label: str
    category: str
    status: RequirementStatus
    severity: RequirementSeverity
    actual_value: str
    expected_value: str
    reason: str = ""


@dataclass(frozen=True)
class CompatibilityMatrixReport:
    """Bilan complet des critères Web évalués sur une vidéo."""

    checks: tuple[RequirementCheck, ...]

    @property
    def total_count(self) -> int:
        return len(self.checks)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.checks if c.status == RequirementStatus.PASS)

    @property
    def warn_count(self) -> int:
        return sum(1 for c in self.checks if c.status == RequirementStatus.WARN)

    @property
    def failed_count(self) -> int:
        return sum(1 for c in self.checks if c.status == RequirementStatus.FAIL)

    @property
    def required_passed(self) -> bool:
        return not any(
            c.severity == RequirementSeverity.REQUIRED and c.status == RequirementStatus.FAIL
            for c in self.checks
        )

    @property
    def score_percent(self) -> float:
        if not self.checks:
            return 100.0
        return round((self.passed_count / len(self.checks)) * 100.0, 1)

    @property
    def compatibility_level(self) -> CompatibilityLevel:
        if not self.required_passed or self.failed_count > 0:
            return CompatibilityLevel.INCOMPATIBLE
        if self.warn_count > 0:
            return CompatibilityLevel.PARTIAL
        return CompatibilityLevel.FULL

    @property
    def failed_checks(self) -> tuple[RequirementCheck, ...]:
        return tuple(c for c in self.checks if c.status == RequirementStatus.FAIL)

    @property
    def warning_checks(self) -> tuple[RequirementCheck, ...]:
        return tuple(c for c in self.checks if c.status == RequirementStatus.WARN)

    def checks_by_category(self, category: str) -> tuple[RequirementCheck, ...]:
        return tuple(c for c in self.checks if c.category == category)


class WebCompatibilityEvaluator:
    """Évalue un MediaProfile face aux critères WebCompatibilityCriteria."""

    def __init__(
        self,
        criteria: WebCompatibilityCriteria,
        preferred_audio_lang: str | None = None,
    ) -> None:
        self._criteria = criteria
        self._preferred_audio_lang = (
            preferred_audio_lang.strip().lower() if preferred_audio_lang else None
        )

    @staticmethod
    def select_audio_stream(
        audio_streams: tuple[AudioStreamInfo, ...],
        preferred_lang: str | None,
    ) -> AudioStreamInfo | None:
        """Sélectionne la piste audio cible selon --lang, sinon piste default ou première piste."""
        if not audio_streams:
            return None
        if preferred_lang:
            target = preferred_lang.strip().lower()
            for stream in audio_streams:
                if stream.language and stream.language.lower() == target:
                    return stream
        for stream in audio_streams:
            if stream.is_default:
                return stream
        return audio_streams[0]

    @staticmethod
    def _make_check(
        *,
        key: str,
        label: str,
        category: str,
        passed: bool,
        severity: RequirementSeverity,
        actual_value: str,
        expected_value: str,
        reason: str = "",
        warn_only: bool = False,
    ) -> RequirementCheck:
        if passed:
            status = RequirementStatus.PASS
            effective_reason = ""
        elif warn_only:
            status = RequirementStatus.WARN
            effective_reason = reason
        else:
            status = RequirementStatus.FAIL
            effective_reason = reason
        return RequirementCheck(
            key=key,
            label=label,
            category=category,
            status=status,
            severity=severity,
            actual_value=actual_value,
            expected_value=expected_value,
            reason=effective_reason,
        )

    def evaluate(
        self,
        profile: MediaProfile,
        source_path: Path | None = None,
    ) -> CompatibilityMatrixReport:
        """Produit la matrice complète de compatibilité Web avec niveau de succès."""
        checks: list[RequirementCheck] = []
        checks.extend(self._evaluate_container(profile, source_path))
        checks.extend(self._evaluate_video(profile))
        checks.extend(self._evaluate_audio(profile))
        checks.extend(self._evaluate_subtitles(profile))

        report = CompatibilityMatrixReport(checks=tuple(checks))
        logger.info(
            "Web compatibility evaluated: level=%s score=%.1f%% (%d/%d PASS, %d WARN, %d FAIL)",
            report.compatibility_level.value,
            report.score_percent,
            report.passed_count,
            report.total_count,
            report.warn_count,
            report.failed_count,
        )
        if report.failed_checks or report.warning_checks:
            logger.debug(
                "Compatibility gaps: fail=%s warn=%s",
                [c.key for c in report.failed_checks],
                [c.key for c in report.warning_checks],
            )
        return report

    def _evaluate_container(
        self,
        profile: MediaProfile,
        source_path: Path | None,
    ) -> list[RequirementCheck]:
        c = profile.container
        cr = self._criteria
        tokens = {tok.strip().lower() for tok in c.format_name.split(",") if tok.strip()}
        format_ok = bool(tokens & {fmt.lower() for fmt in cr.allowed_container_formats})
        ext_ok = (
            source_path is None
            or source_path.suffix.lower() == cr.required_extension.lower()
        )
        container_ok = format_ok and ext_ok

        checks = [
            self._make_check(
                key="container.format",
                label="Conteneur MP4",
                category="container",
                passed=container_ok,
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{c.format_name} ({source_path.suffix if source_path else 'n/a'})",
                expected_value=f"{'/'.join(cr.allowed_container_formats)} ({cr.required_extension})",
                reason="Le conteneur ou l'extension doit être MP4 pour compatibilité web universelle",
            )
        ]

        if cr.require_faststart:
            faststart_ok = c.has_faststart is True
            checks.append(
                self._make_check(
                    key="container.faststart",
                    label="Atome moov en début (faststart)",
                    category="container",
                    passed=faststart_ok,
                    severity=RequirementSeverity.RECOMMENDED,
                    actual_value=str(c.has_faststart),
                    expected_value="True",
                    reason="Nécessite un remux -movflags +faststart pour démarrage instantané",
                    warn_only=True,
                )
            )

        if cr.reject_sensitive_metadata:
            checks.append(
                self._make_check(
                    key="container.metadata",
                    label="Absence de métadonnées sensibles",
                    category="container",
                    passed=not c.has_sensitive_metadata,
                    severity=RequirementSeverity.RECOMMENDED,
                    actual_value="présentes" if c.has_sensitive_metadata else "aucune",
                    expected_value="aucune",
                    reason="Tags GPS ou appareil à purger pour la confidentialité",
                    warn_only=True,
                )
            )

        if cr.reject_extra_streams:
            has_extra = len(c.extra_stream_types) > 0
            checks.append(
                self._make_check(
                    key="container.extra_streams",
                    label="Absence de flux parasites (data/tmcd/pochette)",
                    category="container",
                    passed=not has_extra,
                    severity=RequirementSeverity.RECOMMENDED,
                    actual_value=", ".join(c.extra_stream_types) if has_extra else "aucun",
                    expected_value="aucun",
                    reason="Les flux annexes peuvent perturber certains lecteurs ou alourdir le MP4",
                    warn_only=True,
                )
            )

        return checks

    def _evaluate_video(self, profile: MediaProfile) -> list[RequirementCheck]:
        v = profile.video
        cr = self._criteria

        norm_rot = abs(v.rotation) % 360
        eff_w, eff_h = (v.height, v.width) if norm_rot in (90, 270) else (v.width, v.height)
        max_long = max(cr.max_width, cr.max_height)
        max_short = min(cr.max_width, cr.max_height)
        resolution_ok = (
            eff_w > 0
            and eff_h > 0
            and max(eff_w, eff_h) <= max_long
            and min(eff_w, eff_h) <= max_short
        )

        checks: list[RequirementCheck] = [
            self._make_check(
                key="video.codec",
                label="Codec vidéo Web (H.264)",
                category="video",
                passed=v.codec_name.lower() in {c.lower() for c in cr.allowed_video_codecs},
                severity=RequirementSeverity.REQUIRED,
                actual_value=v.codec_name,
                expected_value="/".join(cr.allowed_video_codecs),
                reason="H.264 requis pour compatibilité universelle tous navigateurs/iOS",
            ),
            self._make_check(
                key="video.pix_fmt",
                label="Format de pixels 4:2:0 8-bit",
                category="video",
                passed=(v.pix_fmt or "").lower() == cr.required_pix_fmt.lower(),
                severity=RequirementSeverity.REQUIRED,
                actual_value=v.pix_fmt or "unknown",
                expected_value=cr.required_pix_fmt,
                reason="yuv420p est requis pour Safari/iOS et décodeurs matériels",
            ),
            self._make_check(
                key="video.bit_depth",
                label="Profondeur 8-bit max",
                category="video",
                passed=v.bit_depth <= cr.max_bit_depth,
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{v.bit_depth}-bit",
                expected_value=f"<= {cr.max_bit_depth}-bit",
                reason="Le 10-bit/12-bit échoue sur de nombreux décodeurs web",
            ),
            self._make_check(
                key="video.alpha",
                label="Absence de canal alpha (transparence)",
                category="video",
                passed=cr.allow_alpha or not v.has_alpha,
                severity=RequirementSeverity.REQUIRED,
                actual_value="alpha présent" if v.has_alpha else "opaque",
                expected_value="opaque",
                reason="H.264 MP4 ne supporte pas la transparence",
            ),
            self._make_check(
                key="video.hdr",
                label="Plage dynamique SDR (non HDR)",
                category="video",
                passed=cr.allow_hdr or not v.is_hdr,
                severity=RequirementSeverity.REQUIRED,
                actual_value="HDR" if v.is_hdr else "SDR",
                expected_value="SDR",
                reason="Une source HDR nécessite un tone-mapping vers SDR bt709",
            ),
            self._make_check(
                key="video.resolution",
                label="Résolution <= 1080p",
                category="video",
                passed=resolution_ok,
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{eff_w}x{eff_h}",
                expected_value=f"<= {cr.max_width}x{cr.max_height}",
                reason="Downscale requis pour maîtriser bande passante et décodage mobile",
            ),
            self._make_check(
                key="video.even_dimensions",
                label="Dimensions paires",
                category="video",
                passed=(not cr.require_even_dimensions) or (v.width % 2 == 0 and v.height % 2 == 0),
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{v.width}x{v.height}",
                expected_value="largeur & hauteur paires",
                reason="yuv420p impose des dimensions paires",
            ),
            self._make_check(
                key="video.rotation",
                label="Rotation physique normalisée (0°)",
                category="video",
                passed=(not cr.require_zero_rotation) or (norm_rot == 0),
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{norm_rot}°",
                expected_value="0°",
                reason="La rotation métadonnée doit être appliquée aux pixels",
            ),
            self._make_check(
                key="video.sar",
                label="Pixels carrés (SAR 1:1)",
                category="video",
                passed=(not cr.require_square_sar) or (v.sample_aspect_ratio in (None, "1:1")),
                severity=RequirementSeverity.REQUIRED,
                actual_value=v.sample_aspect_ratio or "1:1",
                expected_value="1:1",
                reason="Un SAR anamorphique déforme l'image dans certains lecteurs web",
            ),
            self._make_check(
                key="video.fps",
                label="Cadence <= 30 fps",
                category="video",
                passed=0 < v.fps <= cr.max_fps + 0.05,
                severity=RequirementSeverity.REQUIRED,
                actual_value=f"{v.fps:.2f} fps",
                expected_value=f"<= {cr.max_fps:.0f} fps",
                reason="Cap à 30 fps pour réduire le coût CPU et le poids",
            ),
            self._make_check(
                key="video.cfr",
                label="Fréquence constante (CFR)",
                category="video",
                passed=(not cr.require_cfr) or (not v.is_vfr),
                severity=RequirementSeverity.REQUIRED,
                actual_value="VFR" if v.is_vfr else "CFR",
                expected_value="CFR",
                reason="Le VFR provoque des désynchronisations audio/vidéo sur le web",
            ),
        ]

        bitrate_kbps = (v.bit_rate / 1000.0) if v.bit_rate is not None else None
        bitrate_ok = bitrate_kbps is None or bitrate_kbps <= cr.max_video_bitrate_kbps
        checks.append(
            self._make_check(
                key="video.bitrate",
                label="Débit vidéo maîtrisé",
                category="video",
                passed=bitrate_ok,
                severity=RequirementSeverity.RECOMMENDED,
                actual_value=f"{bitrate_kbps:.0f} kbps" if bitrate_kbps is not None else "inconnu",
                expected_value=f"<= {cr.max_video_bitrate_kbps} kbps",
                reason="Débit élevé pouvant provoquer du buffering sur connexion moyenne",
                warn_only=True,
            )
        )

        primaries_ok = v.color_primaries == cr.preferred_color_primaries
        checks.append(
            self._make_check(
                key="video.color_primaries",
                label="Colorimétrie BT.709 tagguée",
                category="video",
                passed=primaries_ok,
                severity=RequirementSeverity.RECOMMENDED,
                actual_value=v.color_primaries or "non tagguée",
                expected_value=cr.preferred_color_primaries,
                reason="Le tag explicite bt709 garantit des couleurs fidèles entre navigateurs",
                warn_only=True,
            )
        )

        range_ok = v.color_range in (None, cr.preferred_color_range)
        checks.append(
            self._make_check(
                key="video.color_range",
                label="Plage couleur TV (limited)",
                category="video",
                passed=range_ok,
                severity=RequirementSeverity.RECOMMENDED,
                actual_value=v.color_range or "tv (implicite)",
                expected_value=cr.preferred_color_range,
                reason="La plage full/pc non convertie peut écraser les noirs/blancs sur Safari",
                warn_only=True,
            )
        )

        return checks

    def _evaluate_audio(self, profile: MediaProfile) -> list[RequirementCheck]:
        cr = self._criteria
        streams = profile.audio_streams
        checks: list[RequirementCheck] = []

        if not streams:
            checks.append(
                self._make_check(
                    key="audio.presence",
                    label="Gestion piste audio (muet toléré)",
                    category="audio",
                    passed=cr.allow_muted,
                    severity=RequirementSeverity.REQUIRED,
                    actual_value="0 piste (muette)",
                    expected_value="0+ piste" if cr.allow_muted else ">= 1 piste",
                    reason="Aucune piste audio détectée",
                )
            )
            return checks

        if cr.require_single_audio_track:
            checks.append(
                self._make_check(
                    key="audio.single_track",
                    label="Mono-piste audio",
                    category="audio",
                    passed=len(streams) == 1,
                    severity=RequirementSeverity.REQUIRED,
                    actual_value=f"{len(streams)} piste(s)",
                    expected_value="1 piste",
                    reason="Sélection mono-audio requise (via --lang ou piste par défaut)",
                )
            )

        selected = self.select_audio_stream(streams, self._preferred_audio_lang)
        assert selected is not None

        if self._preferred_audio_lang is not None:
            lang_matches = (selected.language or "").lower() == self._preferred_audio_lang
            checks.append(
                self._make_check(
                    key="audio.preferred_lang",
                    label=f"Langue audio demandée ({self._preferred_audio_lang})",
                    category="audio",
                    passed=lang_matches,
                    severity=RequirementSeverity.RECOMMENDED,
                    actual_value=selected.language or "und",
                    expected_value=self._preferred_audio_lang,
                    reason="Langue demandée absente des métadonnées, repli sur piste par défaut",
                    warn_only=True,
                )
            )

        checks.extend(
            [
                self._make_check(
                    key="audio.codec",
                    label="Codec audio Web (AAC)",
                    category="audio",
                    passed=selected.codec_name.lower()
                    in {c.lower() for c in cr.allowed_audio_codecs},
                    severity=RequirementSeverity.REQUIRED,
                    actual_value=selected.codec_name,
                    expected_value="/".join(cr.allowed_audio_codecs),
                    reason="AAC-LC est requis pour compatibilité universelle dans MP4",
                ),
                self._make_check(
                    key="audio.sample_rate",
                    label="Fréquence audio standard (44.1/48 kHz)",
                    category="audio",
                    passed=(
                        selected.sample_rate is not None
                        and selected.sample_rate in cr.allowed_sample_rates
                    ),
                    severity=RequirementSeverity.REQUIRED,
                    actual_value=f"{selected.sample_rate} Hz"
                    if selected.sample_rate is not None
                    else "inconnue",
                    expected_value=" / ".join(f"{r} Hz" for r in cr.allowed_sample_rates),
                    reason="Les fréquences exotiques causent des erreurs Web Audio / Safari",
                ),
                self._make_check(
                    key="audio.channels",
                    label="Canaux audio <= Stéréo (2.0)",
                    category="audio",
                    passed=selected.channels is not None and selected.channels <= cr.max_channels,
                    severity=RequirementSeverity.REQUIRED,
                    actual_value=f"{selected.channels} ch"
                    if selected.channels is not None
                    else "inconnu",
                    expected_value=f"<= {cr.max_channels} ch",
                    reason="Le surround 5.1/7.1 doit être downmixé en stéréo pour le web",
                ),
            ]
        )
        return checks

    def _evaluate_subtitles(self, profile: MediaProfile) -> list[RequirementCheck]:
        cr = self._criteria
        if cr.allow_embedded_subtitles:
            return []
        has_subs = len(profile.subtitle_streams) > 0
        return [
            self._make_check(
                key="subtitles.embedded",
                label="Absence de sous-titres embarqués non web",
                category="subtitles",
                passed=not has_subs,
                severity=RequirementSeverity.RECOMMENDED,
                actual_value=f"{len(profile.subtitle_streams)} piste(s)" if has_subs else "aucune",
                expected_value="aucune",
                reason="Les sous-titres embarqués MP4 (mov_text/PGS) ne sont pas supportés uniformément sur Chrome/Firefox",
                warn_only=True,
            )
        ]
