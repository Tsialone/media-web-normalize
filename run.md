# Execution Guide (`run.md`)

> **Current status (CLI-only mode)**:
> - **Video CLI**: full normalization to Web MP4 (`normalize`), compatibility matrix + decision (`check-web`), inspection (`inspect`), health check (`check`), and splitting (`split`) via `main.py`.

---

## 1. Prepare a Video

Place your video file in **`storage/inputs/`**, for example:

```text
storage/inputs/my_video.mp4
```

*(You can also pass a relative name inside `storage/segments/`, e.g. `my_video/segment_0000.mp4`, or a full path.)*

---

## 2. Available Commands (`main.py`)

### A. Normalize a Video to Web MP4 (`normalize`) *(recommended)*

By default (**Option A — direct stream**), `normalize` processes the video continuously without creating intermediate segments (only 1x extra disk space): health check, profile extraction, Web matrix, optimal decision (`REMUX` or `TRANSCODE_*`), resource-constrained processing (`veryfast`, `CRF 23`, `4 Mbps`, `AAC 128k`, `-threads 2`), and final validation:

```powershell
python main.py normalize my_video.mp4
```

The final file is created by default in **`storage/outputs/<filename>.mp4`**.

Useful options:
- Select the audio language to keep as single-track audio (e.g. `fra`, `eng`):
  ```powershell
  python main.py normalize my_video.mkv --lang fra
  ```
- Choose the encoding device (`cpu` by default, `gpu` for NVENC/QSV/AMF, or `auto`):
  ```powershell
  python main.py normalize my_video.mkv --lang fra --device gpu
  ```
- Quickly test a single part of the video (enables splitting, e.g. part 1 of 1 minute):
  ```powershell
  python main.py normalize my_video.mkv --minutes 1 --parts "[1:1]" --lang fra
  ```
- Force chunked splitting mode over the entire video (`--split`):
  ```powershell
  python main.py normalize my_video.mkv --minutes 5 --split --lang fra
  ```
- Specify a custom output path or a faster CPU preset:
  ```powershell
  python main.py normalize my_video.mkv --lang fra --output storage/outputs/demo.mp4 --preset faster
  ```
- JSON output:
  ```powershell
  python main.py normalize my_video.mkv --lang fra --json
  ```

---

### B. Evaluate Web Compatibility and Decision (`check-web`)

Displays the full Web criteria matrix (`PASS` / `WARN` / `FAIL`), overall score, compatibility level (`FULL`, `PARTIAL`, `INCOMPATIBLE`), and **recommended decision** (`COPY_AS_IS`, `REMUX`, `TRANSCODE_AUDIO`, `TRANSCODE_VIDEO`, `TRANSCODE_FULL`, `REJECT`):

```powershell
python main.py check-web my_video.mp4
```

Useful options:
- Prioritize a target audio language on a multi-audio video (e.g. `fra`, `eng`):
  ```powershell
  python main.py check-web my_video.mkv --lang fra
  ```
- Combine with splitting and export as JSON:
  ```powershell
  python main.py check-web my_video.mkv --minutes 1 --parts "[1:2]" --lang fra --json --cleanup
  ```

---

### C. Full Inspection (`inspect`)

Runs the entire Sprint 1 flow: splitting if needed, health check, and extraction of all characteristics (container, video, HDR/rotation/VFR, audio, subtitles):

```powershell
python main.py inspect my_video.mp4
```

Useful options:
- Split into 1-minute chunks and inspect only parts 1 to 2:
  ```powershell
  python main.py inspect my_video.mp4 --minutes 1 --parts "[1:2]"
  ```
- Structured JSON output (useful for debugging or downstream automation):
  ```powershell
  python main.py inspect my_video.mp4 --json
  ```
- Automatically clean up temporary segments after analysis:
  ```powershell
  python main.py inspect my_video.mp4 --minutes 1 --cleanup
  ```

---

### D. Check Video Health Only (`check`)

```powershell
python main.py check my_video.mp4
```

Checks: valid container, real video stream (excluding `attached_pic`), dimensions/duration, timestamp consistency, and decoding integrity (full decode if `<= 30s`, otherwise fast start/middle/end sampling; add `--full` to force 100% full decode).

---

### E. Split Video Only (`split`)

```powershell
python main.py split my_video.mp4 --minutes 1
```

Useful options:
- Keep only specific parts (`[1:2]`, `1:2`, `2:`, `:2`, `2`, `1,3`, 1-indexed):
  ```powershell
  python main.py split my_video.mp4 --minutes 1 --parts "[1:2]"
  ```
- Split **and** check the health of each kept segment:
  ```powershell
  python main.py split my_video.mp4 --minutes 1 --parts "[1:2]" --check
  ```
- Customize output folder *(default: `storage/segments/<filename>/`)*:
  ```powershell
  python main.py split my_video.mp4 --minutes 1 --job-id test1
  ```
- Clean up temporary segments right after:
  ```powershell
  python main.py split my_video.mp4 --minutes 1 --cleanup
  ```

---

## 3. Logs

On every `main.py` run, logs are written to:
- **Rotating file**: **`storage/logs/transcodage.log`** *(5 MB max per file, 3 backups)*.
- **Console**: `stderr` (so `--json` output on `stdout` stays clean).

Common options across all commands:
- Change log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`):
  ```powershell
  python main.py inspect my_video.mp4 --log-level DEBUG
  ```
- Disable writing to the log file:
  ```powershell
  python main.py check my_video.mp4 --no-log-file
  ```

---

## 4. Google Drive / Kaggle Batch (`scripts/kaggle_batch.py`)

Sequential execution (1 video at a time) from Google Drive via `rclone` and `main.py normalize`, without ever deleting originals:

```bash
python scripts/kaggle_batch.py --remote gdrive --source-dir "movies" --upload-dir "movies_mp4"
```

Resume and error handling (via `.log_<source_folder_name>` and `state` synced in `--upload-dir`):
- **Retry only failed videos (`[error]`)**:
  ```bash
  python scripts/kaggle_batch.py --remote gdrive --source-dir "movies" --upload-dir "movies_mp4" --only-errors
  ```
- **Re-run everything including previous failures**:
  ```bash
  python scripts/kaggle_batch.py --remote gdrive --source-dir "movies" --upload-dir "movies_mp4" --retry-failed
  ```
- **Preview the queue without downloading or transcoding**:
  ```bash
  python scripts/kaggle_batch.py --remote gdrive --source-dir "movies" --upload-dir "movies_mp4" --only-errors --dry-run
  ```

---

## 5. Run All Project Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
