# Project Context — Web-Optimized Video Normalization

## 1. Main Objective
Build a system capable of **normalizing any input video** (various formats, codecs, resolutions, frame rates, and color spaces) into a **universal web-optimized MP4**, while operating reliably under **limited hardware resources**.

---

## 2. Target Environment & Resource Constraints
- **Target infrastructure**: Small VPS or container with limited resources (typically **1–2 vCPU**, **1–2 GB RAM**, **no GPU** / no hardware acceleration).
- **Resource efficiency imperatives**:
  - **Strictly bounded concurrency**: process **1 job at a time** to prevent CPU saturation and Out-Of-Memory (OOM) errors.
  - **FFmpeg thread limiting**: explicit control of internal parallelism (`-threads`) and system priorities if needed to preserve host responsiveness.
  - **Temporary disk control**: systematic cleanup of temporary files at the end of processing (on success, error, or timeout).
  - **1-pass preferred**: avoid 2-pass encoding or CPU/RAM-heavy codecs (AV1/HEVC) in favor of an efficient H.264 profile.

---

## 3. Output Profile Specification (Universal Web MP4)
The goal is a lightweight file, immediately playable across all browsers (Chrome, Firefox, Safari, iOS/Android) without client-side re-encoding.

| Parameter | Target | Notes |
| --- | --- | --- |
| **Container** | MP4 (`.mp4`) | `-movflags +faststart` flag mandatory for instant progressive streaming startup |
| **Video codec** | H.264 (`libx264`) | Universal web compatibility, web-friendly profile (e.g., `high` or `main` 8-bit) |
| **Pixel format** | `yuv420p` (8-bit) | Mandatory for Safari/iOS and web players |
| **Max resolution** | **1080p** (`1920x1080` max depending on orientation) | Proportional downscale if source exceeds; **never upscale**; even final dimensions |
| **Frame rate (FPS)** | **30 fps max** | Cap at 30 fps if source is higher (e.g., 60/120 fps), keep if lower, normalize VFR to CFR |
| **Quality / Size** | Balance very small size / clean quality | CRF encoding (with VBV / maxrate cap to avoid streaming spikes) and CPU-appropriate preset |
| **Colorimetry / HDR** | **SDR 8-bit (`bt709`)** | Detect HDR / 10-bit sources (iPhone Dolby Vision, HLG, PQ) and **cleanly tone-map to SDR** |
| **Audio** | Optimized AAC (or no track if muted) | Stereo (or keep mono), standard sample rate (44.1/48 kHz), moderate web bitrate; **strict tolerance for muted videos** |

---

## 4. Architecture & Tech Stack
- **Language & Interface**: **Python** with **CLI** (`main.py`) for direct execution, inspection, and batch processing.
- **Media engine**: **FFmpeg** and **FFprobe** invoked via controlled subprocesses (error capture, strict timeout, clean termination on cancellation/timeout).

---

## 5. Input Validation & Guardrails
Before any transcoding, every input file must go through an inspection and protection phase:
1. **Preliminary `ffprobe` analysis**:
   - Verify it is a genuine media file containing a valid video stream.
   - Extract key metadata: codec, resolution, rotation/SAR/DAR, FPS, pix_fmt, color space (HDR vs SDR), duration, audio presence.
2. **Anti-abuse / anti-OOM guardrails**:
   - Early rejection if file size, duration, or dimensions exceed configurable thresholds.
   - Bounded execution timeout on `ffprobe` and `ffmpeg`.
   - Clean handling of edge cases: videos without audio, VFR (Variable Frame Rate) videos, mobile rotation metadata, varied formats (`.mov`, `.mkv`, `.webm`, `.avi`, `.gif`, etc.), corrupted files.

---

## 6. Intentionally Deferred Points (to be detailed in other `.md` files in `contexts/`)
- **Storage & I/O**: input sources and output destinations (local disk, S3/R2/MinIO, retention policy).
- **Exact FFmpeg tuning**: exact CRF, preset, VBV maxrate, tone-mapping filter (performance vs quality on 1–2 vCPU).
