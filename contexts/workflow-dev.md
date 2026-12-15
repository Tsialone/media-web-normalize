# Development Workflow — Analysis & Decision Pipeline

This document describes the initial step-by-step processing flow before final transcoding execution: **splitting**, **integrity check**, **key feature extraction**, and **normalization decision**.

---

## Flow Overview

```text
[Input Video]
       │
       ▼
1. Split into X-minute segments
       │
       ▼
2. Health check (integrity & decodability)
       │
       ▼
3. Extract key features (Container, Video, Audio, Subtitles...)
       │
       ▼
4. Normalization decision (Reject / Remux / Targeted transcode + filters)
```

---

## Step 1 — Split Video into `X` Minutes

### Objective
Limit memory/CPU load per processing unit, avoid long blocks on a small VPS (1–2 vCPU / 1–2 GB RAM), and allow chunk-by-chunk processing/verification.

### Expected Behavior
- Configurable parameter `X` (target segment duration, in minutes).
- If the video is `<= X` minutes: a single segment (no actual splitting needed).
- If the video is `> X` minutes: split into sequential segments (`part_001`, `part_002`, ...).
- **Preferred fast method (no re-encoding)**: segment splitting (`-f segment -segment_time ... -c copy`) to avoid consuming CPU before analysis/decision.

### Technical Notes
- `-c copy` splits on **keyframes**: actual segment durations may vary slightly around `X` minutes.
- Some broken containers or formats without a reliable index (e.g. GIF, some WebM/AVI/raw streams) may require a minimal preliminary read or tolerant remux/split.
- Preserve ordering between segments and clean up temporary segments when finished.

---

## Step 2 — Verify Video Health

### Objective
Ensure before spending transcoding CPU that the input (or each segment) is a real, usable, uncorrupted media file.

### Checks to Perform
1. **File & container validity**:
   - Non-empty file, recognized by `ffprobe` as a valid media format (block fake files / misleading extensions).
   - Usable duration (`> 0`), within configured bounds (size, max total duration).
2. **Presence of at least one real video stream**:
   - At least 1 `video` stream that is not merely an embedded still image (`attached_pic` / cover art).
3. **Decoding & timestamp health**:
   - No fatal decoding errors (truncated stream, missing headers, blocking corrupted packets).
   - Fast check via sampling or lightweight decode pass (`ffmpeg -v error -i ... -f null -` bounded by timeout / keypoint probing depending on CPU budget) to detect silent corruption.
   - Timestamp consistency (valid `PTS`/`DTS`, no extreme drift or abnormal frozen frames).

### Possible Outcomes
- **Healthy** → proceed to Step 3.
- **Corrupted / unreadable / out of bounds** → clean rejection with explicit error code + cleanup of temporary files.

---

## Step 3 — Extract Key Features for Normalization Decision

For each healthy video (or segment), `ffprobe` extracts a normalized technical profile (internal JSON) grouped by category:

### 3.1 Container
- `format_name` (mp4, mov, mkv, webm, avi, gif, etc.)
- `size` (bytes) & `duration` (exact duration)
- Global `bit_rate`
- `moov` atom position (already `faststart` or at end of file, if MP4)
- Presence of auxiliary streams (`data`, `tmcd`, chapters, `attached_pic`) and sensitive metadata (GPS, device tags)

### 3.2 Video Stream (primary stream)
- `codec_name` & `profile` / `level` (e.g. `h264 High@4.1`, `hevc Main 10`, `vp9`, `av1`, `gif`)
- `width` / `height` (raw dimensions) + `displaymatrix` / `rotate` (actual orientation portrait vs landscape)
- `sample_aspect_ratio` (`SAR`) & `display_aspect_ratio` (`DAR`)
- `pix_fmt` & bit depth (e.g. `yuv420p` 8-bit vs `yuv420p10le` 10-bit vs `rgba` / `pal8` with alpha)
- `r_frame_rate` vs `avg_frame_rate` (**CFR vs VFR** detection + effective frame rate)
- Colorimetry: `color_space`, `color_transfer`, `color_primaries`, `color_range` (**SDR `bt709` vs HDR PQ/HLG/Dolby Vision**, `tv` vs `pc` range)
- Video stream `bit_rate` (if available)

### 3.3 Audio Streams (0, 1, or N tracks)
- Number of audio tracks (`0` = muted video)
- For each track:
  - `index`, `codec_name` (aac, opus, mp3, ac3, eac3, dts, flac...)
  - `sample_rate` (e.g. 44100, 48000, 22050...)
  - `channels` & `channel_layout` (mono, stereo, 5.1...)
  - `bit_rate`
  - `language` tags (ISO 639) and `disposition` (`default`, `forced`, `commentary`...)

### 3.4 Subtitle & Other Streams
- Number of subtitle tracks
- For each track: `codec_name` (text: `subrip`/`ass`/`webvtt`/`mov_text` vs bitmap: `hdmv_pgs_subtitle`/`dvd_subtitle`), `language`, `disposition`
- Presence of embedded Closed Captions in the video stream (if detected)

---

## Step 4 — Normalization Decision (Output Matrix)

From the extracted key features, the engine produces a deterministic **normalization plan** before launching FFmpeg:

| Decision | Typical Condition | Produced Action |
| --- | --- | --- |
| **Reject** | Invalid file, no real video, blocking corruption, or out of limits | Immediate stop + error report |
| **Light Remux (`copy`)** *(optional per final rule)* | Already H.264 `yuv420p` 8-bit `bt709`, ≤1080p, ≤30fps CFR, SAR 1:1, zero rotation, AAC audio 44.1/48k stereo/mono | Stream copy + `-movflags +faststart` + metadata purge |
| **Video Transcode + Audio Copy** | Non-compliant video (HEVC, >1080p, >30fps, VFR, HDR, rotation, SAR != 1:1, GIF...) but web-compliant AAC audio | `libx264` re-encode + required filters, `-c:a copy` |
| **Full Transcode** | Both video AND audio non-compliant (e.g. MKV AC3/Opus + HEVC 4K HDR) | `libx264` video + `aac` audio re-encode + filters |
| **Muted Video** | `0` audio tracks detected | Video-only transcode (`-an`), no error |

### Filter Decisions Dynamically Generated from Key Features
- **If `rotate` / `displaymatrix` present** → apply physical rotation + normalize final dimensions (portrait/landscape).
- **If dimensions > 1080p** → enable proportional downscale with even dimensions (`-2`), never upscale.
- **If `SAR != 1:1`** → normalize to square pixels (`setsar=1`).
- **If `VFR` or `FPS > 30`** → force `CFR` and cap at `30 fps`.
- **If `HDR` / `10-bit` detected** → downscale first, then `tone-mapping` pipeline to `SDR bt709` + `yuv420p` (`tv`).
- **If `alpha` channel (`rgba`, `yuva420p`, `pal8`)** → composite onto solid background before `yuv420p` conversion.
- **If audio > 2 channels** → downmix to stereo (`-ac 2`); if exotic `sample_rate` → resample to `48000` Hz.
- **If multi-audio / subtitles** → apply chosen policy (select primary/requested track, drop non-web subtitles).
