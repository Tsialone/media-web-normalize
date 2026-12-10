from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

VIDEO_EXTENSIONS = frozenset({
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".webm",
    ".m4v",
    ".flv",
    ".ts",
    ".mts",
    ".m2ts",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".ogv",
    ".gif",
})

_DEFAULT_MAX_SIZE_BYTES = 8 * 1024 * 1024 * 1024  # 8 GiB
_DEFAULT_DISK_BUFFER_BYTES = 1 * 1024 * 1024 * 1024  # 1 GiB
_UNWANTED_TAG_RE = re.compile(
    r"(?:^|[._\-\s]+)(?:web[\s._-]*optimized|optimized)(?=$|[._\-\s]+)",
    re.IGNORECASE,
)
_SCRIPTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPTS_DIR.parent


class BatchRunnerError(RuntimeError):
    """Erreur bloquante de configuration ou de connexion rclone."""


@dataclass(frozen=True)
class CommandOutput:
    """Résultat minimal d'exécution d'un sous-processus."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandExecutor = Callable[[Sequence[str]], CommandOutput]


def default_work_dir() -> Path:
    """Retourne le répertoire scratch temporaire (préfère /kaggle/temp hors /kaggle/working)."""
    kaggle_temp = Path("/kaggle/temp")
    if kaggle_temp.is_dir():
        return kaggle_temp / "transcodage_batch"
    return Path(tempfile.gettempdir()) / "transcodage_batch"


def _normalize_remote_dir(raw_dir: str) -> str:
    """Nettoie un chemin dossier rclone (supprime ./, \\ et / superflus)."""
    normalized = raw_dir.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.strip("/")
    return "" if normalized == "." else normalized


def default_batch_log_path(source_dir: str) -> Path:
    """Retourne scripts/.log_<nom_dossier_download> assaini pour suivre [success] et [error]."""
    cleaned = _normalize_remote_dir(source_dir)
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned).strip("_") or "root"
    return _SCRIPTS_DIR / f".log_{sanitized}"


def parse_batch_log(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Parse un fichier .log_<dossier> structuré en sections [success] et [error]."""
    success_entries: dict[str, str] = {}
    error_entries: dict[str, str] = {}
    section: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line == "[success]":
            section = "success"
            continue
        if line == "[error]":
            section = "error"
            continue
        rel_path = line.split(" | ", 1)[0].strip()
        if not rel_path:
            continue
        if section == "success":
            success_entries[rel_path] = line
        elif section == "error":
            error_entries[rel_path] = line
    return success_entries, error_entries


@dataclass(frozen=True)
class BatchConfig:
    """Configuration du traitement batch Google Drive via rclone et main.py."""

    remote: str
    source_dir: str
    upload_dir: str
    work_dir: Path | None = None
    log_file: Path | None = None
    rclone_conf: Path | None = None
    rclone_bin: str = "rclone"
    python_bin: str = sys.executable
    cli_path: Path = _REPO_ROOT / "main.py"
    device: str = "auto"
    lang: str | None = "fra"
    threads: int = 4
    preset: str = "veryfast"
    crf: int = 23
    timeout_seconds: int = 14400
    max_duration_seconds: int = 18000
    max_file_size_bytes: int = _DEFAULT_MAX_SIZE_BYTES
    max_session_seconds: float = 11.0 * 3600.0
    drive_chunk_size: str = "64M"
    tpslimit: float = 4.0
    retries: int = 5
    dry_run: bool = False
    skip_failed: bool = True
    only_errors: bool = False
    ignore_success_log: bool = False
    state_filename: str = "_batch_status.jsonl"

    def __post_init__(self) -> None:
        if not self.remote.strip():
            raise ValueError("remote cannot be empty")
        if self.threads <= 0:
            raise ValueError("threads must be strictly positive")
        if not 0 <= self.crf <= 51:
            raise ValueError("crf must be between 0 and 51")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be strictly positive")
        if self.max_duration_seconds <= 0:
            raise ValueError("max_duration_seconds must be strictly positive")
        if self.max_file_size_bytes <= 0:
            raise ValueError("max_file_size_bytes must be strictly positive")
        if self.max_session_seconds <= 0:
            raise ValueError("max_session_seconds must be strictly positive")

    @property
    def resolved_work_dir(self) -> Path:
        return self.work_dir if self.work_dir is not None else default_work_dir()

    @property
    def resolved_log_file(self) -> Path:
        return (
            self.log_file
            if self.log_file is not None
            else default_batch_log_path(self.source_dir)
        )


def _upload_subdir_prefix(source_dir: str, upload_dir: str) -> str | None:
    """Retourne le préfixe relatif si upload_dir est un sous-dossier de source_dir."""
    norm_src = _normalize_remote_dir(source_dir)
    norm_dst = _normalize_remote_dir(upload_dir)
    if not norm_dst:
        return None
    if not norm_src:
        return f"{norm_dst}/"
    prefix = f"{norm_src}/"
    if norm_dst.startswith(prefix):
        rel = norm_dst[len(prefix) :].strip("/")
        return f"{rel}/" if rel else None
    return None


def clean_video_stem(name: str) -> str:
    """Retire les extensions conteneur répétées et les tags indésirables (optimized...)."""
    stem = name
    while True:
        suffix = PurePosixPath(stem).suffix.lower()
        if suffix in VIDEO_EXTENSIONS and len(stem) > len(suffix):
            stem = stem[: -len(suffix)]
        else:
            break
    cleaned = _UNWANTED_TAG_RE.sub(".", stem)
    cleaned = re.sub(r"\.{2,}", ".", cleaned).strip("._- ")
    return cleaned or stem


def clean_video_output_rel_path(rel_path: str) -> str:
    """Construit un chemin de sortie .mp4 propre (sans double extension ni tag optimized)."""
    src_posix = PurePosixPath(rel_path)
    cleaned_stem = clean_video_stem(src_posix.name)
    return str(src_posix.with_name(f"{cleaned_stem}.mp4"))


@dataclass(frozen=True)
class DriveVideoEntry:
    """Vidéo source découverte sur Google Drive."""

    rel_path: str
    size_bytes: int
    md5: str | None = None
    remote_id: str | None = None
    custom_output_rel_path: str | None = None

    @property
    def output_rel_path(self) -> str:
        """Nom de sortie MP4 propre (ex: film.mkv -> film.mp4 ; film [mkv].mp4 si collision)."""
        if self.custom_output_rel_path is not None:
            return self.custom_output_rel_path
        return clean_video_output_rel_path(self.rel_path)

    @property
    def legacy_output_rel_path(self) -> str:
        """Ancien format de sortie (ex: film.mkv -> film.mkv.mp4) pour compatibilité."""
        return f"{self.rel_path}.mp4"


@dataclass
class BatchSummary:
    """Compteurs finaux d'exécution d'une session batch."""

    total_found: int = 0
    skipped_existing: int = 0
    skipped_failed: int = 0
    skipped_too_large: int = 0
    succeeded: int = 0
    failed: int = 0
    stopped_for_time_budget: bool = False
    stopped_for_disk_space: bool = False


def _default_executor(
    cmd: Sequence[str],
    *,
    stream_stderr: bool = True,
    stderr_writer: Callable[[str], None] | None = None,
) -> CommandOutput:
    """Exécute un sous-processus en streamant stderr en direct (sans bloquer stdout)."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    writer = stderr_writer or (lambda line: print(line, file=sys.stderr, end="", flush=True))

    with proc:
        def _drain_stdout() -> None:
            assert proc.stdout is not None
            stdout_chunks.append(proc.stdout.read())

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                stderr_chunks.append(line)
                if stream_stderr:
                    writer(line)

        t_out = threading.Thread(target=_drain_stdout, daemon=True)
        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_out.start()
        t_err.start()
        returncode = proc.wait()
        t_out.join()
        t_err.join()

    return CommandOutput(
        returncode=returncode,
        stdout="".join(stdout_chunks),
        stderr="".join(stderr_chunks),
    )


def _join_remote_path(remote: str, base_dir: str, rel_path: str = "") -> str:
    """Construit une cible rclone propre (ex: gdrive:source/sub/video.mkv)."""
    clean_remote = remote.rstrip(":")
    parts = [_normalize_remote_dir(p) for p in (base_dir, rel_path)]
    joined = "/".join(p for p in parts if p)
    return f"{clean_remote}:{joined}"


def _read_kaggle_secret(secret_name: str) -> str | None:
    """Lit un Kaggle Secret si l'environnement kaggle_secrets est disponible."""
    try:
        from kaggle_secrets import UserSecretsClient  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        value = UserSecretsClient().get_secret(secret_name)
    except (OSError, RuntimeError, ValueError, LookupError):
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _unflatten_ini_text(text: str) -> str:
    """Restaure les retours à la ligne d'un rclone.conf aplati sur 1 ligne (ex: Kaggle Secrets)."""
    out: list[str] = []
    brace_depth = 0
    in_quotes = False
    escaped = False
    i = 0
    n = len(text)
    key_pattern = re.compile(r"[A-Za-z0-9_]+\s*=")
    section_pattern = re.compile(r"\[[^\]\r\n]+\]")

    while i < n:
        ch = text[i]
        if brace_depth > 0:
            out.append(ch)
            if in_quotes:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_quotes = False
            else:
                if ch == '"':
                    in_quotes = True
                elif ch == "{":
                    brace_depth += 1
                elif ch == "}":
                    brace_depth -= 1
            i += 1
            continue

        if ch == "{":
            brace_depth += 1
            out.append(ch)
            i += 1
            continue

        if ch == "[":
            sec_match = section_pattern.match(text, i)
            if sec_match is not None:
                if out and out[-1] != "\n":
                    out.append("\n")
                out.append(sec_match.group(0))
                out.append("\n")
                i = sec_match.end()
                while i < n and text[i] == " ":
                    i += 1
                continue

        if ch.isspace():
            j = i
            while j < n and text[j].isspace():
                j += 1
            if j < n and (text[j] == "[" or key_pattern.match(text, j) is not None):
                if out and out[-1] != "\n":
                    out.append("\n")
                i = j
                continue

        out.append(ch)
        i += 1

    return "".join(out).strip()


def normalize_rclone_conf_text(raw_conf: str) -> str:
    """Accepte rclone.conf brut, Base64, échappé (\\n) ou aplati sur une seule ligne."""
    text = raw_conf.strip()
    if "[" not in text:
        try:
            decoded = base64.b64decode(text, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            decoded = ""
        if "[" in decoded:
            text = decoded.strip()

    if "\n" not in text and "\\n" in text:
        text = text.replace("\\n", "\n").strip()

    if "\n" not in text:
        text = _unflatten_ini_text(text)

    return text + "\n"


def resolve_rclone_config(
    explicit_path: Path | None,
    work_dir: Path,
    *,
    secret_reader: Callable[[str], str | None] = _read_kaggle_secret,
) -> Path:
    """Résout ou matérialise rclone.conf (chemin explicite, env, Kaggle Secret, ou ~/.config)."""
    if explicit_path is not None:
        if not explicit_path.is_file():
            raise BatchRunnerError(f"rclone.conf introuvable : {explicit_path}")
        return explicit_path

    env_path = os.getenv("RCLONE_CONF_PATH")
    if env_path:
        candidate = Path(env_path)
        if not candidate.is_file():
            raise BatchRunnerError(f"RCLONE_CONF_PATH introuvable : {candidate}")
        return candidate

    raw_conf = os.getenv("RCLONE_CONF") or secret_reader("RCLONE_CONF")
    if raw_conf:
        target = work_dir / "rclone.conf"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(normalize_rclone_conf_text(raw_conf), encoding="utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            pass
        return target

    default_conf = Path.home() / ".config" / "rclone" / "rclone.conf"
    if default_conf.is_file():
        return default_conf

    raise BatchRunnerError(
        "Aucune configuration rclone trouvée. Fournissez --rclone-conf, "
        "la variable d'environnement RCLONE_CONF / RCLONE_CONF_PATH, "
        "ou le Kaggle Secret 'RCLONE_CONF'."
    )


def _is_video_filename(rel_path: str) -> bool:
    return Path(rel_path).suffix.lower() in VIDEO_EXTENSIONS


def _safe_local_path(base_dir: Path, rel_path: str) -> Path:
    """Convertit un chemin relatif Drive en chemin local sûr sous base_dir."""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    candidate = (base_dir / normalized).resolve()
    resolved_base = base_dir.resolve()
    if resolved_base not in candidate.parents and candidate != resolved_base:
        raise BatchRunnerError(f"Chemin relatif dangereux détecté : {rel_path!r}")
    return candidate


def _cleanup_file_and_empty_parents(file_path: Path, stop_root: Path) -> None:
    """Supprime un fichier local et ses sous-dossiers devenus vides jusqu'à stop_root."""
    file_path.unlink(missing_ok=True)
    resolved_root = stop_root.resolve()
    parent = file_path.parent
    while parent.resolve() != resolved_root and resolved_root in parent.resolve().parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


class KaggleDriveBatchRunner:
    """Orchestre : connexion rclone -> download -> main.py normalize -> upload -> remove local."""

    def __init__(
        self,
        config: BatchConfig,
        *,
        executor: CommandExecutor = _default_executor,
        clock: Callable[[], float] = time.monotonic,
        disk_free_fn: Callable[[Path], int] | None = None,
        secret_reader: Callable[[str], str | None] = _read_kaggle_secret,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self._config = config
        self._executor = executor
        self._clock = clock
        self._disk_free_fn = disk_free_fn or (lambda p: shutil.disk_usage(p).free)
        self._secret_reader = secret_reader
        self._log = log_fn or (lambda msg: print(msg, flush=True))
        self._work_dir = config.resolved_work_dir
        self._in_dir = self._work_dir / "in"
        self._out_dir = self._work_dir / "out"
        self._state_file = self._work_dir / config.state_filename
        self._log_file = config.resolved_log_file
        self._success_log: dict[str, str] = {}
        self._error_log: dict[str, str] = {}
        self._rclone_conf_path: Path | None = None

    def _rclone_base_args(self) -> list[str]:
        assert self._rclone_conf_path is not None
        return [self._config.rclone_bin, "--config", str(self._rclone_conf_path)]

    def _rclone_transfer_flags(self) -> list[str]:
        return [
            "--transfers",
            "1",
            "--drive-chunk-size",
            self._config.drive_chunk_size,
            "--tpslimit",
            str(self._config.tpslimit),
            "--retries",
            str(self._config.retries),
            "--low-level-retries",
            "10",
            "--stats",
            "15s",
            "--stats-one-line",
            "--stats-log-level",
            "NOTICE",
        ]

    def _run_rclone_checked(self, args: Sequence[str], context: str) -> CommandOutput:
        result = self._executor([*self._rclone_base_args(), *args])
        if result.returncode != 0:
            code_hint = (
                f"signal {-result.returncode}" if result.returncode < 0 else f"code {result.returncode}"
            )
            detail = result.stderr.strip() or result.stdout.strip() or code_hint
            if "didn't find section in config file" in detail:
                remotes_res = self._executor([*self._rclone_base_args(), "listremotes"])
                remotes = [
                    r.strip().rstrip(":")
                    for r in remotes_res.stdout.splitlines()
                    if r.strip()
                ]
                hint = (
                    f"Remotes disponibles dans rclone.conf : {remotes}"
                    if remotes
                    else "Aucun remote détecté dans rclone.conf (vérifiez le contenu/retours à la ligne du secret)."
                )
                detail = f"{detail} | {hint}"
            raise BatchRunnerError(f"{context} : {detail}")
        return result

    def connect(self) -> None:
        """Initialise les dossiers scratch, résout rclone.conf et vérifie les dossiers Drive."""
        self._in_dir.mkdir(parents=True, exist_ok=True)
        self._out_dir.mkdir(parents=True, exist_ok=True)
        self._rclone_conf_path = resolve_rclone_config(
            self._config.rclone_conf,
            self._work_dir,
            secret_reader=self._secret_reader,
        )
        src_target = _join_remote_path(self._config.remote, self._config.source_dir)
        dst_target = _join_remote_path(self._config.remote, self._config.upload_dir)
        self._run_rclone_checked(["lsd", src_target], f"Connexion dossier source ({src_target})")
        self._run_rclone_checked(
            ["mkdir", dst_target],
            f"Création/accès dossier upload ({dst_target})",
        )

    def _list_remote_files(self, base_dir: str) -> list[dict[str, object]]:
        target = _join_remote_path(self._config.remote, base_dir)
        out = self._run_rclone_checked(
            ["lsjson", "-R", "--files-only", "--no-mimetype", target],
            f"Inventaire rclone ({target})",
        )
        raw = out.stdout.strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise BatchRunnerError(f"Réponse lsjson inattendue pour {target}")
        return [item for item in parsed if isinstance(item, dict)]

    def _load_existing_logs(self) -> set[str]:
        """Charge le log structuré (.log_<source_dir>) et _batch_status.jsonl si présents."""
        self._success_log = {}
        self._error_log = {}

        if not self._log_file.is_file():
            remote_log = _join_remote_path(
                self._config.remote,
                self._config.upload_dir,
                self._log_file.name,
            )
            try:
                self._log_file.parent.mkdir(parents=True, exist_ok=True)
                self._executor([*self._rclone_base_args(), "copyto", remote_log, str(self._log_file)])
            except OSError:
                pass

        if self._log_file.is_file():
            try:
                succ, err = parse_batch_log(
                    self._log_file.read_text(encoding="utf-8", errors="replace")
                )
                self._success_log.update(succ)
                self._error_log.update(err)
            except OSError:
                pass

        remote_state = _join_remote_path(
            self._config.remote,
            self._config.upload_dir,
            self._config.state_filename,
        )
        res = self._executor([*self._rclone_base_args(), "copyto", remote_state, str(self._state_file)])
        if res.returncode == 0 and self._state_file.is_file():
            for line in self._state_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rel_path = record.get("rel_path")
                if not isinstance(rel_path, str):
                    continue
                if record.get("status") == "failed":
                    detail = str(record.get("detail") or "failed").replace("\n", " ")
                    self._error_log.setdefault(rel_path, f"{rel_path} | reason={detail}")
                elif record.get("status") == "ok":
                    self._error_log.pop(rel_path, None)
                    out_rel = str(record.get("output_rel_path") or f"{rel_path}.mp4")
                    size_b = int(record.get("size_bytes") or 0)
                    self._success_log.setdefault(
                        rel_path,
                        f"{rel_path} | output={out_rel} | size={size_b}",
                    )

        return set(self._error_log.keys())

    def _write_structured_batch_log(self) -> None:
        """Écrit .log_<nom_dossier_download> avec les sections [success] et [error]."""
        lines = [
            f"# source_dir={self._config.source_dir} | upload_dir={self._config.upload_dir}",
            "[success]",
            *(self._success_log[k] for k in sorted(self._success_log)),
            "",
            "[error]",
            *(self._error_log[k] for k in sorted(self._error_log)),
            "",
        ]
        try:
            self._log_file.parent.mkdir(parents=True, exist_ok=True)
            self._log_file.write_text("\n".join(lines), encoding="utf-8")
        except OSError as exc:
            self._log(f"  [WARN] Impossible d'écrire {self._log_file} : {exc}")
            return

        remote_log = _join_remote_path(
            self._config.remote,
            self._config.upload_dir,
            self._log_file.name,
        )
        self._executor([*self._rclone_base_args(), "copyto", str(self._log_file), remote_log])

    def _record_status(self, entry: DriveVideoEntry, status: str, detail: str = "") -> None:
        normalized_detail = " ".join(detail.splitlines()).strip()
        clean_detail = normalized_detail[-500:] if len(normalized_detail) > 500 else normalized_detail
        if status == "ok":
            self._error_log.pop(entry.rel_path, None)
            self._success_log[entry.rel_path] = (
                f"{entry.rel_path} | output={entry.output_rel_path} | size={entry.size_bytes}"
            )
        else:
            self._success_log.pop(entry.rel_path, None)
            self._error_log[entry.rel_path] = f"{entry.rel_path} | reason={clean_detail}"

        self._write_structured_batch_log()

        record = {
            "rel_path": entry.rel_path,
            "output_rel_path": entry.output_rel_path,
            "size_bytes": entry.size_bytes,
            "status": status,
            "detail": clean_detail,
        }
        try:
            with self._state_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            self._log(f"  [WARN] Impossible d'écrire {self._state_file} : {exc}")
            return

        remote_state = _join_remote_path(
            self._config.remote,
            self._config.upload_dir,
            self._config.state_filename,
        )
        self._executor([*self._rclone_base_args(), "copyto", str(self._state_file), remote_state])

    def _has_enough_disk_space(self, file_size_bytes: int) -> bool:
        required = max(file_size_bytes * 2 + _DEFAULT_DISK_BUFFER_BYTES, _DEFAULT_DISK_BUFFER_BYTES)
        return self._disk_free_fn(self._work_dir) >= required

    def download_video(self, entry: DriveVideoEntry, local_in: Path) -> None:
        local_in.parent.mkdir(parents=True, exist_ok=True)
        src = _join_remote_path(self._config.remote, self._config.source_dir, entry.rel_path)
        self._run_rclone_checked(
            ["copyto", src, str(local_in), *self._rclone_transfer_flags()],
            f"Download ({entry.rel_path})",
        )
        if not local_in.is_file() or local_in.stat().st_size == 0:
            raise BatchRunnerError(f"Fichier téléchargé vide ou absent : {local_in}")

    def run_cli_normalize(self, local_in: Path, local_out: Path) -> CommandOutput:
        local_out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self._config.python_bin,
            str(self._config.cli_path),
            "normalize",
            str(local_in),
            "-o",
            str(local_out),
            "--device",
            self._config.device,
            "--threads",
            str(self._config.threads),
            "--preset",
            self._config.preset,
            "--crf",
            str(self._config.crf),
            "--timeout",
            str(self._config.timeout_seconds),
            "--max-duration",
            str(self._config.max_duration_seconds),
            "--no-log-file",
            "--json",
        ]
        if self._config.lang:
            cmd.extend(["--lang", self._config.lang])
        return self._executor(cmd)

    def upload_video(self, local_out: Path, entry: DriveVideoEntry) -> None:
        if not local_out.is_file() or local_out.stat().st_size == 0:
            raise BatchRunnerError(f"Sortie MP4 vide ou absente : {local_out}")
        dst = _join_remote_path(
            self._config.remote,
            self._config.upload_dir,
            entry.output_rel_path,
        )
        self._run_rclone_checked(
            ["copyto", str(local_out), dst, *self._rclone_transfer_flags()],
            f"Upload ({entry.output_rel_path})",
        )

    def cleanup_local(self, local_in: Path, local_out: Path) -> None:
        _cleanup_file_and_empty_parents(local_in, self._in_dir)
        _cleanup_file_and_empty_parents(local_out, self._out_dir)

    def run(self) -> BatchSummary:
        """Exécute la boucle complète 1 fichier à la fois dans la limite du budget horaire."""
        started_at = self._clock()
        self.connect()
        summary = BatchSummary()

        raw_sources = self._list_remote_files(self._config.source_dir)
        existing_outputs = {
            str(item["Path"]): int(item.get("Size") or 0)
            for item in self._list_remote_files(self._config.upload_dir)
            if isinstance(item.get("Path"), str)
        }
        failed_paths = self._load_existing_logs()
        skip_failed_effective = self._config.skip_failed and not self._config.only_errors

        excluded_prefix = _upload_subdir_prefix(
            self._config.source_dir,
            self._config.upload_dir,
        )
        valid_items: list[dict[str, object]] = []
        stem_counts: Counter[str] = Counter()
        for item in sorted(raw_sources, key=lambda x: str(x.get("Path", ""))):
            rel_path = item.get("Path")
            if not isinstance(rel_path, str) or not _is_video_filename(rel_path):
                continue
            if excluded_prefix is not None and rel_path.startswith(excluded_prefix):
                continue
            valid_items.append(item)
            stem_counts[clean_video_output_rel_path(rel_path)] += 1

        success_output_stems = {
            clean_video_output_rel_path(src_path) for src_path in self._success_log
        }
        queue: list[DriveVideoEntry] = []
        for item in valid_items:
            rel_path = str(item["Path"])
            summary.total_found += 1
            size_bytes = int(item.get("Size") or 0)
            if size_bytes <= 0 or size_bytes > self._config.max_file_size_bytes:
                summary.skipped_too_large += 1
                continue

            src_posix = PurePosixPath(rel_path)
            stem_mp4 = clean_video_output_rel_path(rel_path)
            if stem_counts[stem_mp4] > 1:
                ext_tag = src_posix.suffix.lstrip(".").lower() or "src"
                cleaned_base = clean_video_stem(src_posix.name)
                custom_out = str(src_posix.with_name(f"{cleaned_base} [{ext_tag}].mp4"))
            else:
                custom_out = stem_mp4

            entry = DriveVideoEntry(
                rel_path=rel_path,
                size_bytes=size_bytes,
                md5=(
                    str(item["Hashes"]["MD5"])
                    if isinstance(item.get("Hashes"), dict) and "MD5" in item["Hashes"]
                    else None
                ),
                remote_id=str(item["ID"]) if item.get("ID") is not None else None,
                custom_output_rel_path=custom_out,
            )
            already_in_success_log = (
                not self._config.ignore_success_log
                and not self._config.only_errors
                and (rel_path in self._success_log or stem_mp4 in success_output_stems)
            )
            raw_stem_mp4 = str(src_posix.with_suffix(".mp4"))
            already_on_drive = (
                existing_outputs.get(entry.output_rel_path, 0) > 0
                or existing_outputs.get(stem_mp4, 0) > 0
                or existing_outputs.get(raw_stem_mp4, 0) > 0
                or existing_outputs.get(entry.legacy_output_rel_path, 0) > 0
            )
            if already_in_success_log or already_on_drive:
                summary.skipped_existing += 1
                continue
            if self._config.only_errors and rel_path not in failed_paths:
                continue
            if skip_failed_effective and rel_path in failed_paths:
                summary.skipped_failed += 1
                continue
            queue.append(entry)

        free_gib = self._disk_free_fn(self._work_dir) / (1024**3)
        self._log(
            f"[Config] work_dir={self._work_dir} | log_file={self._log_file} "
            f"| free={free_gib:.1f} Gio | device={self._config.device} | lang={self._config.lang}"
        )
        self._log(
            f"[Inventaire] {summary.total_found} vidéo(s) | à traiter={len(queue)} "
            f"| déjà faites={summary.skipped_existing} | ignorées_échec={summary.skipped_failed} "
            f"| hors_taille={summary.skipped_too_large}"
        )

        if self._config.dry_run:
            for entry in queue:
                self._log(f"  [DRY-RUN] {entry.rel_path} ({entry.size_bytes} o) -> {entry.output_rel_path}")
            return summary

        for idx, entry in enumerate(queue, start=1):
            if self._clock() - started_at >= self._config.max_session_seconds:
                summary.stopped_for_time_budget = True
                self._log("[Arrêt préventif] Budget temps session atteint avant nouvelle vidéo.")
                break

            if not self._has_enough_disk_space(entry.size_bytes):
                summary.stopped_for_disk_space = True
                self._log(f"[Arrêt] Espace disque scratch insuffisant pour {entry.rel_path}.")
                break

            local_in = _safe_local_path(self._in_dir, entry.rel_path)
            local_out = _safe_local_path(self._out_dir, entry.output_rel_path)
            size_mib = entry.size_bytes / (1024**2)
            self._log(f"[{idx}/{len(queue)}] Traitement : {entry.rel_path} ({size_mib:.1f} Mio)")

            try:
                self._log(f"  [{idx}/{len(queue)}] [1/3 Download] rclone -> {local_in}")
                self.download_video(entry, local_in)
                self._log(f"  [{idx}/{len(queue)}] [2/3 Normalize] main.py -> {local_out}")
                cli_res = self.run_cli_normalize(local_in, local_out)
                if cli_res.returncode != 0:
                    code_hint = (
                        f"tué par signal {-cli_res.returncode}"
                        if cli_res.returncode < 0
                        else f"code {cli_res.returncode}"
                    )
                    err_detail = cli_res.stderr.strip() or cli_res.stdout.strip() or code_hint
                    raise BatchRunnerError(f"CLI normalize échouée ({code_hint}) : {err_detail}")
                self._log(f"  [{idx}/{len(queue)}] [3/3 Upload] rclone -> {entry.output_rel_path}")
                self.upload_video(local_out, entry)
            except (BatchRunnerError, OSError, ValueError, RuntimeError, LookupError, TypeError) as exc:
                summary.failed += 1
                self._log(f"  [ECHEC] {entry.rel_path} -> {exc}")
                self._record_status(entry, "failed", str(exc))
            else:
                summary.succeeded += 1
                self._log(f"  [OK] {entry.output_rel_path}")
                self._record_status(entry, "ok")
            finally:
                self.cleanup_local(local_in, local_out)

        return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kaggle_batch.py",
        description=(
            "Normalise en batch des vidéos Google Drive via rclone + main.py normalize "
            "(sans supprimer les originaux, upload vers un nouveau dossier)."
        ),
    )
    parser.add_argument("--remote", required=True, help="Nom du remote rclone (ex: gdrive)")
    parser.add_argument("--source-dir", required=True, help="Dossier source sur Drive")
    parser.add_argument("--upload-dir", required=True, help="Nouveau dossier destination sur Drive")
    parser.add_argument(
        "--rclone-conf",
        type=Path,
        default=None,
        help="Chemin vers rclone.conf (sinon RCLONE_CONF_PATH / RCLONE_CONF / Kaggle Secret)",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Dossier temporaire local (défaut: /kaggle/temp/transcodage_batch ou TMPDIR)",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Fichier log [success]/[error] (défaut: scripts/.log_<nom_dossier_source>)",
    )
    parser.add_argument("--device", choices=("cpu", "gpu", "auto"), default="auto")
    parser.add_argument("--lang", default="fra", help="Langue audio cible (défaut: fra)")
    parser.add_argument("--no-lang", action="store_true", help="Ne pas forcer --lang")
    parser.add_argument("--threads", type=int, default=4, help="Threads FFmpeg (défaut: 4)")
    parser.add_argument("--preset", default="veryfast", help="Preset libx264 (défaut: veryfast)")
    parser.add_argument("--crf", type=int, default=23, help="Qualité CRF (défaut: 23)")
    parser.add_argument("--timeout", type=int, default=14400, help="Timeout CLI par vidéo en s (défaut: 14400)")
    parser.add_argument(
        "--max-duration",
        type=int,
        default=18000,
        help="Durée vidéo max acceptée en s (défaut: 18000 = 5h)",
    )
    parser.add_argument("--max-size-gb", type=float, default=8.0, help="Taille max source en Gio")
    parser.add_argument("--max-hours", type=float, default=11.0, help="Arrêt préventif session (h)")
    parser.add_argument("--drive-chunk-size", default="64M", help="Chunk Drive rclone (défaut: 64M)")
    parser.add_argument("--tpslimit", type=float, default=4.0, help="Limite requêtes/s API Drive")
    parser.add_argument("--dry-run", action="store_true", help="Lister sans télécharger ni transcoder")
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retenter aussi les vidéos déjà marquées en échec dans le log / état",
    )
    parser.add_argument(
        "--only-errors",
        action="store_true",
        help="Filtrer et traiter uniquement les vidéos listées sous [error] dans le log",
    )
    parser.add_argument(
        "--ignore-success-log",
        action="store_true",
        help="Ne pas sauter via [success] du log (vérifier uniquement les fichiers présents sur Drive)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = BatchConfig(
        remote=args.remote,
        source_dir=args.source_dir,
        upload_dir=args.upload_dir,
        work_dir=args.work_dir,
        log_file=args.log_file,
        rclone_conf=args.rclone_conf,
        device=args.device,
        lang=None if args.no_lang else args.lang,
        threads=args.threads,
        preset=args.preset,
        crf=args.crf,
        timeout_seconds=args.timeout,
        max_duration_seconds=args.max_duration,
        max_file_size_bytes=int(args.max_size_gb * 1024 * 1024 * 1024),
        max_session_seconds=args.max_hours * 3600.0,
        drive_chunk_size=args.drive_chunk_size,
        tpslimit=args.tpslimit,
        dry_run=args.dry_run,
        skip_failed=not args.retry_failed,
        only_errors=args.only_errors,
        ignore_success_log=args.ignore_success_log,
    )
    runner = KaggleDriveBatchRunner(config)
    try:
        summary = runner.run()
    except (BatchRunnerError, ValueError) as exc:
        print(f"Erreur fatale batch : {exc}", file=sys.stderr)
        return 1

    print(
        f"[Résumé] traitées={summary.succeeded} | échecs={summary.failed} "
        f"| déjà_faites={summary.skipped_existing} | arrêt_temps={summary.stopped_for_time_budget}"
    )
    return 0 if summary.failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
