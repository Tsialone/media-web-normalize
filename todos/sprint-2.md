# Sprint 2 — Web Compatibility Matrix, Decision & MP4 Processing

**Sprint 2 Goal**: From the `HealthReport` and `MediaProfile` extracted in Sprint 1, evaluate each video against a **configurable Web criteria matrix** (a *requirements* system with pass level), derive a **normalization decision** (`SKIP` / `REMUX` / `TRANSCODE_VIDEO` / `TRANSCODE_AUDIO` / `TRANSCODE_FULL` / `REJECT`), and **execute FFmpeg processing** under limited resource constraints (1–2 vCPU, 1–2 GB RAM).

> **Design constraint**: Strictly **OOP (rich model)**. The matrix, decision plan, and processing build upon existing objects (`BaseVideo`, `MediaProfile`, `PipelineConfig`, `CommandRunner`, `Workspace`).

---

## 2-1. Web Compatibility Matrix in `settings.py` & Requirements Evaluator

- [x] **Define Web criteria configuration in `src/transcodage/config/settings.py`**
  - [x] `WebCompatibilityCriteria` dataclass (integrated into `PipelineConfig`) grouping target checks / thresholds:
    - **Container**: allowed formats (`mp4`), `require_faststart = True`, `reject_sensitive_metadata = True`, `reject_extra_streams = True`.
    - **Video**: allowed codecs (`h264`), `required_pix_fmt = "yuv420p"`, `max_bit_depth = 8`, `allow_alpha = False`, `allow_hdr = False`, `max_width = 1920`, `max_height = 1080`, `max_fps = 30.0`, `require_cfr = True`, `require_zero_rotation = True`, `require_square_sar = True`, `max_video_bitrate_kbps` (anti-spike threshold).
    - **Audio**: allowed codecs (`aac`), `allowed_sample_rates = (44100, 48000)`, `max_channels = 2`, `allow_muted = True`, `require_single_audio_track = True` (single-audio selection via `--lang`).
    - **Subtitles**: `allow_embedded_subtitles = False` (clean single-audio MP4 for web compatibility).
- [x] **Create matrix result models (`domain/compatibility.py` or `domain/models.py`)**
  - [x] `RequirementSeverity` (`REQUIRED` / `RECOMMENDED`).
  - [x] `RequirementStatus` (`PASS` / `WARN` / `FAIL`).
  - [x] `RequirementCheck` (`key`, `label`, `category`, `status`, `severity`, `actual_value`, `expected_value`, `reason`).
  - [x] `CompatibilityMatrixReport` (`checks: tuple[RequirementCheck, ...]`, `passed_count`, `warn_count`, `failed_count`, `required_passed`, `score_percent`, `compatibility_level`).
- [x] **Implement evaluator (`WebCompatibilityEvaluator` / `BaseVideo.evaluate_compatibility()`)**
  - [x] Check each `MediaProfile` criterion against `WebCompatibilityCriteria` (PASS/WARN/FAIL checks + score computation).
- [x] **Matrix unit tests**
  - [x] 100% compliant video (100% score, all checks `PASS`).
  - [x] Compliant video except `faststart` / metadata (`WARN` checks or `REMUX` required).
  - [x] 10-bit HDR portrait VFR + AC3 5.1 audio (`FAIL` checks listed with actual vs expected values).

---

## 2-2. Decision Engine (`NormalizationPlan` / `NormalizationDecision`)

- [x] **Define possible decisions (`NormalizationAction`)**
  - [x] `REJECT` (unhealthy video per `HealthReport`).
  - [x] `COPY_AS_IS` (100% Web-compatible, no changes needed).
  - [x] `REMUX` (video & audio streams compliant, but container/faststart/metadata/extra streams need fixing via `-c copy`).
  - [x] `TRANSCODE_AUDIO` (video compliant with `-c:v copy`, audio needs AAC normalization).
  - [x] `TRANSCODE_VIDEO` (audio compliant with `-c:a copy`, video needs re-encoding with required filters).
  - [x] `TRANSCODE_FULL` (both video and audio need re-encoding).
- [x] **Create `NormalizationPlan` & `NormalizationPlanner`**
  - [x] Turn `HealthReport` + `MediaProfile` + `CompatibilityMatrixReport` into a concrete, traceable plan:
    - Chosen action + justification tied to `FAIL`/`WARN` matrix checks.
    - Exact list of enabled video transforms (`autorotate`, `downscale_1080p`, `even_dimensions`, `square_sar`, `cfr_cap_30fps`, `hdr_tonemap_to_sdr`, `alpha_composite`, `yuv420p_bt709`).
    - Enabled audio transforms (`aac_encode`, `downmix_stereo`, `resample_48k`, `mute_an`, track selection via `--lang` / default track).
    - Metadata / subtitle handling (`strip_metadata`, drop auxiliary streams and non-web subtitles).
- [x] **Decision engine unit tests**
  - [x] Verify every branch (`REJECT`, `COPY_AS_IS`, `REMUX`, `TRANSCODE_AUDIO`, `TRANSCODE_VIDEO`, `TRANSCODE_FULL`) and exact filter activation.

---

## 2-3. Resource-Constrained FFmpeg Processing (`Transcoder` / `BaseVideo.normalize`)

- [x] **FFmpeg command builder (`FFmpegCommandBuilder`)**
  - [x] Translate `NormalizationPlan` into deterministic, safe FFmpeg arguments:
    - Resource caps (bounded `-threads`, 1-pass `libx264`, preset `veryfast`, `CRF 23`, `maxrate 4000k` / `bufsize 8000k`, `AAC 128k` stereo audio).
    - **Critical HDR filter order**: downscale ≤ 1080p *before* `zscale`/`tonemap` → `bt709` → `yuv420p` (`tv`).
    - `alpha` handling (composite on solid background before `yuv420p`), `rotation`, `setsar=1`, even dimensions (`-2`), CFR `fps` ≤ 30.
    - `-movflags +faststart`, strip sensitive metadata (`-map_metadata -1`) while preserving useful `language` tags.
- [x] **Execution & Segment Assembly**
  - [x] Process a full video or segment-by-segment in an isolated `Workspace` (with `-f concat -c copy` + final `faststart` if multi-segment).
  - [x] Post-processing verification: verify output exists, is non-empty, passes `check_health()`, and scores 100% on the Web matrix.
  - [x] Detailed logging at every step (decision, FFmpeg command, duration, before/after size, compression ratio).
- [x] **Processing unit & integration tests**
  - [x] `+faststart` remux without re-encoding.
  - [x] Real normalization on synthetic videos (4K/portrait/VFR/muted/5.1 → 100% Web-compatible MP4).

---

## 2-4. CLI Integration (`main.py`) & Documentation (`run.md`)

- [x] **Add CLI commands in `main.py`**
  - [x] `python main.py check-web <video>` (displays compatibility matrix with `PASS`/`WARN`/`FAIL` checks, pass score, and recommended decision, with `--json` option).
  - [x] `python main.py normalize <video>` (runs full pipeline: split → health → extraction → matrix → decision → processing to `storage/outputs/<name>.mp4`, with `--lang`, `--output`).
- [x] **Update `run.md` & `README.md`** with `storage/outputs/` directory and new commands.
