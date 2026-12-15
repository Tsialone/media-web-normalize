# Technical Problems & Constraints — Web MP4 Normalization

This document lists all strict constraints for a web-targeted video, specific issues related to **multi-language audio and subtitles in an `.mp4`**, as well as pitfalls from unpredictable inputs and limited hardware resources (1–2 vCPU, 1–2 GB RAM, no GPU).

---

## 1. Strict Specifications & Characteristics of a Web Video (`.mp4`)

For an `.mp4` file to play reliably, smoothly, and instantaneously across **all browsers and OSes** (Chrome, Firefox, Edge, Safari macOS/iOS, Android WebView) via a `<video>` tag, it must meet strict constraints:

### 1.1 Container (ISO BMFF / MP4)
- **`moov` atom at the start of the file (`-movflags +faststart`)**:
  - Without `faststart`, the index (`moov`) is written at the end of the file after the media data (`mdat`). The browser must download the end via HTTP Range requests (or the entire file if the server does not support `Accept-Ranges`) before displaying the first frame.
  - **Resource impact**: `+faststart` rewrites the final file by moving `moov` to the beginning, temporarily requiring **~2x the output file size** on disk.
- **HTTP compatibility**: the server delivering the final MP4 should support `HTTP 206 Partial Content` (`Accept-Ranges: bytes`) and the proper `Content-Type: video/mp4` to allow seeking.

### 1.2 Video Stream (H.264 / AVC)
- **Codec**: `H.264` (`libx264`). HEVC/H.265 is not universally supported across all OSes/browsers; AV1 is too CPU-expensive without hardware acceleration and missing on older iOS devices.
- **Profile & Level**:
  - **High@L4.0 / L4.1** (or **Main@L3.1/L4.0** for maximum compatibility with very old devices).
  - Too many reference frames (`ref`) or Level > 4.2 can cause hardware decoding failures on mobile/iOS/Smart TV.
- **Pixel format & chroma subsampling**: **`yuv420p` (8-bit, 4:2:0)** strictly mandatory.
  - `yuv420p10le` (10-bit), `yuv422p`, `yuv444p`, or `rgb` cause black screens, decoder crashes, or playback failures on Safari/iOS and many Android devices.
- **Even dimensions & pixel aspect ratio (SAR/PAR)**:
  - Width and height must be **divisible by 2** (ideally multiples of 2 minimum, or 4/8 for efficiency).
  - **Square pixels (`SAR = 1:1`)**: some sources (legacy DV, MPEG-2, anamorphic MKV) have rectangular pixels. Without normalization (`setsar=1` after scaling according to DAR), some web players stretch the image.
- **Orientation / Physical rotation**:
  - Smartphones often record in landscape with a rotation metadata tag (`displaymatrix` / `rotate: 90/180/270`).
  - Rotation must be physically applied to pixels and the rotation metadata removed (note: the order between auto-rotation and `scale` filters must be controlled so max width/height are not swapped on portrait videos).
- **Constant Frame Rate (CFR)**:
  - Screen recordings and phones generate **VFR (Variable Frame Rate)**. VFR causes audio/video desync and seek bugs on the web.
  - Force a capped **CFR** (e.g. ≤ 30 fps).
- **GOP structure / Keyframes (smooth seeking)**:
  - By default, `x264` can space keyframes (IDR) up to 250 frames apart (~8–10s at 30 fps), making scrubbing slow and imprecise in `<video>`.
  - Regular keyframes are needed (e.g. every **2 to 4 seconds**: `-g 60` at 30 fps, or `-force_key_frames`).
- **Colorimetry & Dynamic Range**:
  - Standard web color space: **SDR 8-bit `BT.709`**, **TV/Limited (`tv`)** range (16–235) rather than Full/PC (`pc`/`yuvj420p`), properly tagged (`color_primaries=bt709`, `color_trc=bt709`, `colorspace=bt709`, `color_range=tv`).
  - Unconverted HDR videos (iPhone Dolby Vision, HLG, HDR10 PQ) appear **washed out, grayish, overexposed, or purple/green** (typical of Dolby Vision Profile 5).
- **Bitrate peak capping (VBV)**:
  - Pure `CRF` encoding can spike to 15–30 Mbps on complex scenes (water, confetti, foliage, noise), causing buffering on 4G/average connections. Cap via `maxrate` + `bufsize` (Constrained CRF).

### 1.3 Audio Stream
- **Codec**: **AAC-LC** (`aac`). AC-3, E-AC-3, DTS, FLAC, or PCM are not consistently playable by browsers inside MP4.
- **Sample rate**: **44,100 Hz or 48,000 Hz** (avoid 8 kHz, 22.05 kHz, 96 kHz which cause Web Audio / Safari errors).
- **Channels**: **Mono (1.0) or Stereo (2.0)**. 5.1 / 7.1 sources must be cleanly downmixed to stereo (`-ac 2`), otherwise the center channel (dialogue) may vanish or the stream may be rejected.
- **Volume / Loudness**: large variations across user videos; requires deciding between audio normalization (EBU R128) and its CPU/RAM cost.

---

## 2. Multi-Language (Audio) and Subtitle Issues in an `.mp4`

This is one of the trickiest areas of web video engineering. **What works in VLC often fails in a browser with `<video src="video.mp4">`.**

### 2.1 Multi-language audio issues in an `.mp4`

1. **Near-zero browser support in progressive MP4**:
   - Even if an `.mp4` contains multiple tagged AAC audio tracks (`fra`, `eng`, `spa`) with proper `language` and `disposition` fields:
     - **Chrome, Edge, and Firefox** display **no audio track selector** in native `<video src="...mp4">` controls.
     - The `video.audioTracks` JS API is **disabled by default** in Chrome (behind an experimental flag) and not reliably exposed for progressive MP4.
     - Only **Safari / iOS** natively supports switching audio tracks inside an `.mp4`.
   - **Consequence**: on Chrome/Firefox/Android, the user only hears the default track and **cannot switch languages** with a plain `.mp4`.

2. **Default tracks and `disposition`**:
   - If multiple tracks have the `default` flag, or none do, some players play all tracks simultaneously (Safari/QuickTime sometimes) or arbitrarily pick the first physical track.
   - Input language metadata is often missing (`und` = undetermined), inconsistently coded (ISO 639-1 `fr` vs ISO 639-2 `fra`/`fre`), or inconsistent across channels (e.g. track 1 = 5.1 English, track 2 = stereo French, track 3 = director commentary).

3. **File size**:
   - Each extra audio track adds ~96–128 kbps (~0.7 to 1 MB/min), increasing initial download size for all users.

4. **Possible approaches for multi-language audio**:
   - **Option A — Stay pure single-track MP4 (or 1 MP4 per language)**: if using a standard `<video>` player without an advanced JS player, or generating one MP4 per language / selecting only the main track.
   - **Option B — Move to HLS (`.m3u8`) / DASH (`.mpd`)**: the **real web standard** for multi-audio (`hls.js` / `shaka-player` / native Safari), but outside the "single `.mp4` file" deliverable.
   - **Option C — Mux all tracks into `.mp4` (mixed download/Safari use)** + extract separate audio tracks or serve via HLS/MSE if a web player needs switching.

---

### 2.2 Subtitle issues in an `.mp4`

1. **Incompatibility of native MP4 subtitles (`mov_text` / `tx3g`) on the web**:
   - The only standardized text subtitle format inside an `.mp4` is **`mov_text` (`tx3g`)**.
   - However, **Chrome, Firefox, and Edge generally ignore embedded `mov_text` tracks** in `<video src="video.mp4">` (no CC button, no `video.textTracks`). Only Safari/QuickTime/VLC read them natively from MP4.

2. **Source formats incompatible with MP4**:
   - **Graphical / bitmap subtitles** (`PGS` from Blu-ray, `VobSub/dvd_subtitle` from DVD/MKV, `dvb_subtitle`): **cannot be converted to text** (`mov_text` or `.vtt`) with FFmpeg alone. They require either burn-in or an OCR engine (heavy, slow, error-prone).
   - **Styled `.ass` / `.ssa` subtitles** (karaoke, multiple positions, custom fonts, effects):
     - Converted to `mov_text` or `WebVTT`, **all advanced styling is lost** (and overlapping text can become unreadable).
     - With burn-in, `libass` requires **system fonts** to be installed (otherwise characters turn into `□□□` boxes or a fallback font), and rendering consumes more CPU.
   - **Embedded Closed Captions in the video stream (`EIA-608` / `CEA-708`)**: present in some TV/MP4 streams, invisible as a separate stream without specific extraction (`reformat_text` / `ccextractor`).

3. **Encoding, timing, and syntax issues**:
   - Many `.srt` files are encoded in `Windows-1252`, `ISO-8859-1`, or `UTF-16` with/without BOM instead of `UTF-8` -> FFmpeg failure or corrupted accents (`Ã©`).
   - Overlapping, negative, or shifted timestamps relative to video `start_time` after trim/transcode.

4. **3 possible subtitle strategies (and their trade-offs)**:
   - **Strategy 1 — WebVTT sidecars (`.vtt`) + HTML5 `<track>` (recommended for web)**:
     - Extract/convert text tracks (`.srt`, `.ass`, `mov_text`) to external `.vtt` files per language (`video.fr.vtt`, `video.en.vtt`).
     - **100% universal** compatibility with `<video>` + `<track kind="subtitles">`, toggleable, native multi-language, zero video re-encoding to update subtitles.
     - *Limits*: multiple files to manage instead of a single `.mp4`; does not handle bitmap subtitles without OCR or complex `.ass` styling.
   - **Strategy 2 — Burn-in (Hardsub) into the video**:
     - Compatible everywhere, preserves `.ass` styling.
     - *Limits*: **incompatible with multi-language** (only 1 language baked into pixels), cannot be turned off, slightly hurts compression, requires installed fonts, expensive/fragile on bitmap subtitles.
   - **Strategy 3 — Embedded `mov_text` in `.mp4`**:
     - Useful only if the file is meant to be downloaded (VLC, QuickTime, iOS) or combined with `.vtt` extraction for the web.

---

## 3. Issues with Unpredictable Sources ("Any Video")

### 3.1 Corrupted, tricky, or non-video sources
- **Misleading extension**: file renamed to `.mp4` that is actually HTML, SVG, ZIP, or a still image.
- **Animated images (`GIF`, animated `WebP`, `APNG`)**:
  - No audio track.
  - Indexed palette (`pal8`) or **alpha channel (`rgba` / `yuva420p` transparency)**: H.264 does not support transparency. Without compositing onto a solid background (black/white), alpha is dropped or produces visual artifacts.
  - Highly variable frame delays (e.g. 100 fps or 1 frame every 3 seconds) that can skew FPS/CRF calculation.
- **Multiple or unexpected streams in a container**:
  - Embedded cover art (`attached_pic` / MJPEG) detected as a video stream by FFmpeg -> without strict filtering (`-map 0:v:0` excluding `attached_pic`, or `ffprobe` selection), FFmpeg tries to encode the still image or fails.
  - Data streams (`tmcd` Apple timecode, `bin_data`, chapters): certain `data` streams crash the MP4 muxer if blindly copied (`-map 0`).
  - **MKV/MOV → MP4 chapters pitfall (`Referenced QT chapter track not found`)**: mapping only video/audio with `-sn -dn` *(and/or `-map_metadata -1`)* **without `-map_chapters -1`** causes FFmpeg's MP4/MOV muxer to write an orphaned QuickTime chapter track reference. On verification (`ffmpeg -v error -xerror`), the MP4 fails with `Referenced QT chapter track not found`. **Applied rule**: always include **`-map_chapters -1`** during normalization, segment splitting, and concatenation.
- **Mid-stream resolution changes**:
  - Some WebM/TS captures or concatenations change dimensions mid-stream -> the `scale` filter must force a constant output size to prevent `libx264` from crashing.
- **Timestamp offsets (`start_time != 0`, negative PTS, corrupted B-frames)**:
  - Progressive or initial audio/video desynchronization.

### 3.2 HDR / 10-bit to SDR 8-bit conversion (Critical iPhone / Modern Camera Case)
- **Variety of HDR formats**: HLG (iPhone), PQ / HDR10, Dolby Vision (Profiles 5, 8.1, 8.4).
  - **Dolby Vision Profile 5 pitfall**: uses the proprietary `IPTPQc2` color space with no SDR-compatible base layer; a standard `tonemap` produces a purple/green image unless handled by `libplacebo` or a DoVi-capable FFmpeg build (often missing from standard Linux distro packages!).
- **Huge CPU cost of tone-mapping**:
  - Software `zscale -> tonemap=hable/mobius -> zscale -> format=yuv420p` on **1–2 vCPU** can be **3x to 10x slower** than H.264 encoding itself if run at 4K.
  - **Crucial filter order**: you must **downscale to ≤ 1080p before** (or during the first `zscale` step) applying tone-mapping, and verify that the FFmpeg binary includes `libzimg` (`zscale`)!
- **False positives / missing metadata**: some 10-bit videos are actually SDR (`bt709` 10-bit) -> applying HDR tone-mapping makes them too dark and oversaturated.

### 3.3 Privacy & Metadata
- Mobile videos often contain **GPS coordinates**, device model, and software identifiers.
- Stripping everything with `-map_metadata -1` risks also removing `language` tags on audio/subtitle streams unless explicitly re-applied per stream (`-metadata:s:a:0 language=fra`).

---

## 4. Limited Resource Issues (1–2 vCPU, 1–2 GB RAM, no GPU)

### 4.1 OOM (Out-Of-Memory Kill) Risk
- An `ffmpeg` process decoding **4K/8K HEVC/AV1** + complex filters (`zscale`, `loudnorm`, `subtitles`) + `x264` lookahead (`rc-lookahead=40..60`) can easily exceed **1–1.5 GB RAM** and get killed by the Linux OOM killer.
- **1-pass vs 2-pass `loudnorm`**: 2-pass is accurate but requires reading the stream twice; poorly bounded buffers increase RAM/I/O time.

### 4.2 CPU Saturation & Head-of-Line Blocking
- On 1–2 vCPU:
  - A `slow` or `medium` preset on 1080p (and worse on 4K -> 1080p) can run at **0.1x–0.4x realtime** (10 min of video = 25 to 100 min of encoding!).
  - Without limiting `-threads` and process priority (`nice` / `ionice`), FFmpeg can make the host or SSH unresponsive during encoding.

### 4.3 Disk Saturation & Temporary File Leaks
- At any time, a job can require up to **3x to 4x the final size** (source file + encoded output + `faststart` rewrite + extracted subtitles).
- If the process crashes (`SIGKILL` / timeout), files in `/tmp` remain and can fill up the disk until the system locks up.

### 4.4 Counterproductive Effect: Output Larger than Input
- If the input is already a heavily compressed web video (e.g. 720p H.264 at 400 kbps, or ultra-compressed AV1/HEVC), blindly re-encoding at `CRF 23` or `24` can produce an MP4 **2x larger** than the original while degrading quality (generational loss).
- **"Smart Copy / Skip" question**: should we copy the stream without re-encoding (`-c:v copy`) when the source already strictly meets all web specs (H.264 `yuv420p` 8-bit, ≤1080p, ≤30fps CFR, `bt709`, no excessive bitrate spikes)? (Note: `-c:v copy` cannot fix sparse keyframes or bitrate spikes.)

---

## 5. Summary of Key Decisions
1. **Multi-Audio & Subtitle Strategy**: strict single `.mp4` (mono-audio, no embedded subtitles) vs `.mp4` + external `.vtt` sidecars vs HLS.
2. **Policy for already-compliant videos**: systematic re-encoding vs fast *remux* (`-c copy` + `faststart`).
3. **Strict anti-abuse limits**: max accepted duration, max input file size, max input resolution, max timeout per job.
4. **CPU speed / quality budget**: choice of `preset` (`veryfast` / `faster` / `superfast`) and `CRF` + `maxrate` tuned for 1–2 vCPU.
