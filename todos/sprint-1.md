# Sprint 1 — Object-Oriented Foundation, Splitting, Health Check & Extraction

**Sprint 1 Goal**: Establish a **strictly object-oriented (rich domain model)** Python architecture and implement the first three steps of the workflow defined in [workflow-dev.md](../contexts/workflow-dev.md): **splitting**, **health check**, and **key feature extraction**.

> **Design constraint**: No procedural code or anemic verb classes (`VideoSplitter`, `VideoChecker`, etc.). Business logic lives on **real domain objects** via a **concrete base class `BaseVideo`** inherited by `SourceVideo` and `VideoSegment`.

---

## Target OOP Architecture (Sprint 1)

```text
BaseVideo (concrete base class: path, config, runner)
  ├── check_health() -> HealthReport
  ├── extract_profile() -> MediaProfile
  │
  ├── SourceVideo(BaseVideo)
  │     └── split(workspace: Workspace) -> list[VideoSegment]
  │
  └── VideoSegment(BaseVideo)
        └── (index, duration_seconds, is_temporary, parent_path)
            directly inherits check_health() and extract_profile()
```

Collaborating objects:
- **`CommandRunner`** (`Protocol` / interface) → system execution contract (`run_ffprobe`, `run_ffmpeg`) for test isolation; implemented by **`SubprocessMediaRunner`**.
- **`Workspace`** → isolated temporary directory for a job (`create`, `segment_pattern`, `cleanup`).
- **`PipelineConfig`** → typed configuration (`segment_minutes`, size/duration limits, timeouts, `temp_root_dir`).
- **`InspectionPipeline`** → orchestrates the flow (`SourceVideo` → `split` → `VideoSegment.check_health()` → `VideoSegment.extract_profile()` → `Workspace.cleanup()`).

---

## 1. Project Initialization (OOP Skeleton — classes, methods, and models)

- [x] **Initialize Python project structure**
  - [x] Create `pyproject.toml` (Python >= 3.11, minimal dependencies, `pytest` / `ruff` config).
  - [x] Create directory layout under `src/transcodage/` and `tests/`:
    - `config/` (`PipelineConfig`)
    - `domain/` (data models, domain exceptions, `BaseVideo`, `SourceVideo`, `VideoSegment`)
    - `infrastructure/` (`CommandRunner`, `SubprocessMediaRunner`, `Workspace`)
    - `pipeline/` (`InspectionPipeline`)
- [x] **Define configuration & domain exceptions**
  - [x] `PipelineConfig` (`segment_minutes`, `max_file_size_mb`, `max_duration_seconds`, `probe_timeout_seconds`, `split_timeout_seconds`, `health_timeout_seconds`, `temp_root_dir`).
  - [x] Exception hierarchy: `TranscodeError` (base), `InvalidMediaError`, `CorruptedMediaError`, `MediaSplitError`, `CommandTimeoutError`, `ResourceLimitError`.
- [x] **Define domain models (Value Objects / Dataclasses)**
  - [x] `HealthReport` (`is_healthy`, `errors`, `warnings`, `has_video_stream`, `decode_errors_count`).
  - [x] `ContainerInfo`, `VideoStreamInfo`, `AudioStreamInfo`, `SubtitleStreamInfo`, and aggregate `MediaProfile`.
- [x] **Create class skeletons & method signatures (without heavy logic)**
  - [x] `CommandRunner` (`Protocol`) and `SubprocessMediaRunner`.
  - [x] `Workspace` (`prepare()`, `path_for(...)`, `cleanup()`, `__enter__`/`__exit__` context manager support).
  - [x] `BaseVideo` (concrete base class with `check_health()` and `extract_profile()` signatures).
  - [x] `SourceVideo(BaseVideo)` (`split(workspace: Workspace) -> list[VideoSegment]` signature).
  - [x] `VideoSegment(BaseVideo)` (`index`, `duration_seconds`, `is_temporary`, `parent_path` attributes).
  - [x] `InspectionPipeline` (`inspect(input_path: Path)` signature).

---

## 2. Splitting on `SourceVideo` (`SourceVideo.split`)

- [x] **Implement `SourceVideo.split(workspace: Workspace) -> list[VideoSegment]`**
  - [x] Minimal pre-checks: file existence, size `<= max_file_size_mb`, quick duration read via `CommandRunner`.
  - [x] If `duration <= X minutes`: return `[VideoSegment(..., index=0, is_temporary=False)]` pointing to source, avoiding unnecessary copy.
  - [x] If `duration > X minutes`: split into `X`-minute segments in `workspace` via `ffmpeg -f segment -segment_time <X*60> -reset_timestamps 1 -c copy`.
  - [x] Protect mapping against auxiliary streams (`data`, `tmcd`, etc.) that can break `-c copy`.
  - [x] Handle formats not directly segmentable with `-c copy` (e.g. GIF / unindexed streams) cleanly without silent crashes.
  - [x] Return an ordered list of `VideoSegment` (all ready for `check_health()` and `extract_profile()` via inheritance).
- [x] **Unit & integration tests for `SourceVideo.split`**
  - [x] Video `< X` min (1 segment returned, `is_temporary=False`).
  - [x] Video `> X` min (N ordered segments created in `Workspace`).
  - [x] Error/timeout handling and cleanup via `Workspace.cleanup()`.

---

## 3. Health Check on `BaseVideo` (`BaseVideo.check_health`)

- [x] **Implement `BaseVideo.check_health() -> HealthReport` in base class**
  - [x] **Container & bounds check**: verify `ffprobe` recognizes a valid media format, non-empty file, duration `> 0` and `<= max_duration_seconds`.
  - [x] **Real video stream check**: verify at least 1 `codec_type == "video"` stream excluding embedded cover art (`disposition.attached_pic == 1`).
  - [x] **Integrity & decodability check**: run a lightweight verification pass (`ffmpeg -v error -xerror -i ... -f null -` bounded by timeout) to catch truncated streams, broken headers, or fatal decoding errors.
  - [x] **Timestamp consistency**: detect blocking anomalies (invalid `PTS`/`DTS`, inconsistent duration).
  - [x] Return a structured `HealthReport` (available identically on `SourceVideo` and each `VideoSegment`).
- [x] **Tests for `BaseVideo.check_health`**
  - [x] Healthy video (with and without audio).
  - [x] Fake video file (e.g. text/HTML file renamed to `.mp4`).
  - [x] Audio-only / still image / file with only `attached_pic`.
  - [x] Truncated or corrupted file.

---

## 4. Key Feature Extraction on `BaseVideo` (`BaseVideo.extract_profile`)

- [x] **Implement `BaseVideo.extract_profile() -> MediaProfile` in base class**
  - [x] Run `ffprobe` JSON (`-show_format -show_streams`) via `CommandRunner` and hydrate domain objects:
  - [x] **Container (`ContainerInfo`)**: `format_name`, `duration`, `size`, `bit_rate`, `moov` position detection if MP4, presence of auxiliary streams (`data`, `tmcd`, `attached_pic`) and sensitive metadata (GPS, device tags).
  - [x] **Primary Video Stream (`VideoStreamInfo`)**:
    - `codec_name`, `profile`, `level`, `bit_rate`
    - `width`, `height`, `rotation` extraction (`displaymatrix` / `rotate` tag), actual orientation (portrait vs landscape)
    - `sample_aspect_ratio` (`SAR`) and `display_aspect_ratio` (`DAR`)
    - `pix_fmt`, bit depth (8-bit vs 10-bit), alpha channel detection (`rgba`, `yuva420p`, `pal8`)
    - `r_frame_rate` vs `avg_frame_rate` → **CFR vs VFR** detection and effective FPS
    - Colorimetry (`color_space`, `color_transfer`, `color_primaries`, `color_range`) → **SDR `bt709` vs HDR** detection (PQ, HLG, Dolby Vision) and range (`tv` vs `pc`)
  - [x] **Audio Streams (`list[AudioStreamInfo]`)**:
    - Explicit handling from `0` tracks (muted video) up to `N` tracks
    - `index`, `codec_name`, `sample_rate`, `channels`, `channel_layout`, `bit_rate`, `language`, `disposition` (`default`, `forced`, `commentary`)
  - [x] **Subtitle Streams (`list[SubtitleStreamInfo]`)**:
    - `index`, `codec_name`, **text** (`subrip`, `ass`, `webvtt`, `mov_text`) vs **bitmap** (`hdmv_pgs_subtitle`, `dvd_subtitle`) categorization, `language`, `disposition`
  - [x] Return `MediaProfile` ready to feed the decision engine (Sprint 2).
- [x] **Tests for `BaseVideo.extract_profile`**
  - [x] Standard MP4 H.264 + AAC video.
  - [x] Portrait mobile video with rotation metadata and HDR/10-bit.
  - [x] Muted / VFR / multi-audio + subtitles video.

---

## Sprint 1 Definition of Done
- 100% object-oriented model around concrete base class `BaseVideo` (`SourceVideo` and `VideoSegment` inherit its methods without duplication).
- `InspectionPipeline` splits the video into `X`-minute segments if needed, checks health (`segment.check_health()`), and extracts key features (`segment.extract_profile()`) with guaranteed `Workspace` cleanup.
- All Sprint 1 tests pass.
