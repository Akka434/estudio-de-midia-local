"""Utilitários compartilhados: caminhos, binários, perfis, logs e formatação."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
    RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)).resolve()
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    RESOURCE_ROOT = PROJECT_ROOT

PROFILES_PATH = PROJECT_ROOT / "perfis.json"


def get_icon_path() -> Path | None:
    """Retorna o caminho do ícone (.ico) tanto em modo Python quanto no executável (.exe)."""
    for candidate in (
        RESOURCE_ROOT / "assets" / "icone.ico",
        PROJECT_ROOT / "assets" / "icone.ico",
    ):
        if candidate.is_file():
            return candidate
    return None

MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".m4v", ".ts", ".mts", ".m2ts",
    ".mpg", ".mpeg", ".vob", ".3gp", ".ogv", ".asf",
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma",
}


def load_profiles() -> dict[str, Any]:
    """Carrega as configurações e perfis de perfis.json."""
    with PROFILES_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_project_dir(key: str, default_name: str) -> Path:
    """Retorna uma pasta do projeto e garante que ela exista."""
    try:
        cfg = load_profiles()
        rel = cfg.get("geral", {}).get(key, default_name)
    except Exception:
        rel = default_name
    path = (PROJECT_ROOT / rel).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logger(name: str = "media_studio") -> logging.Logger:
    """Configura log local em _tecnico/logs/app.log."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    log_dir = get_project_dir("pasta_logs", "_tecnico/logs")
    log_file = log_dir / "app.log"

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger


def _creation_flags() -> int:
    """Evita abrir janelas pretas do console ao chamar subprocessos no Windows."""
    if os.name == "nt":
        return subprocess.CREATE_NO_WINDOW
    return 0


@lru_cache(maxsize=16)
def find_binary(name: str) -> str | None:
    """Localiza binários no projeto (_tecnico), no PATH ou na pasta do WinGet."""
    exe_name = f"{name}.exe" if os.name == "nt" and not name.endswith(".exe") else name

    # 1. Pasta portátil local do projeto
    local_candidates = [
        PROJECT_ROOT / "_tecnico" / "bin" / exe_name,
        PROJECT_ROOT / "_tecnico" / exe_name,
    ]
    for candidate in local_candidates:
        if candidate.is_file():
            return str(candidate)

    # 2. PATH atual
    found = shutil.which(name)
    if found:
        return found

    # 3. Pastas oficiais do WinGet no Windows (caso o PATH da sessão ainda não tenha atualizado)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_links = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / exe_name
        if winget_links.is_file():
            return str(winget_links)

        winget_pkgs = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            for match in winget_pkgs.rglob(exe_name):
                if match.is_file():
                    return str(match)

    return None


def ensure_binaries_in_path() -> dict[str, str | None]:
    """Garante que os diretórios de ffmpeg, ffprobe, deno e aria2c estejam no PATH do processo."""
    binaries: dict[str, str | None] = {}
    current_path = os.environ.get("PATH", "")
    path_parts = current_path.split(os.pathsep) if current_path else []
    added = False

    for tool in ("ffmpeg", "ffprobe", "deno", "aria2c"):
        bin_path = find_binary(tool)
        binaries[tool] = bin_path
        if bin_path:
            parent_dir = str(Path(bin_path).parent)
            if parent_dir not in path_parts:
                path_parts.insert(0, parent_dir)
                added = True

    if added:
        os.environ["PATH"] = os.pathsep.join(path_parts)

    return binaries


@lru_cache(maxsize=1)
def check_nvenc_available() -> bool:
    """Verifica se o FFmpeg instalado suporta codificação por placa NVIDIA (h264_nvenc)."""
    ffmpeg_path = find_binary("ffmpeg")
    if not ffmpeg_path:
        return False
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_creation_flags(),
        )
        return "h264_nvenc" in proc.stdout
    except Exception:
        return False


def get_unique_output_path(output_dir: Path, stem: str, ext: str) -> Path:
    """Gera um caminho único para não sobrescrever arquivos existentes."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_ext = ext.lstrip(".")
    candidate = output_dir / f"{stem}.{clean_ext}"
    counter = 1
    while candidate.exists():
        candidate = output_dir / f"{stem} ({counter}).{clean_ext}"
        counter += 1
    return candidate


def format_duration(seconds: float | int | None) -> str:
    """Formata segundos em HH:MM:SS ou MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_bytes(num_bytes: float | int | None) -> str:
    """Formata tamanho em bytes para leitura humana."""
    if not num_bytes or num_bytes < 0:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} PB"


def open_folder(path: Path) -> None:
    """Abre uma pasta no Explorador de Arquivos do Windows."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])


def list_input_media_files(folder: Path) -> list[Path]:
    """Lista arquivos de áudio/vídeo disponíveis em uma pasta (somente leitura)."""
    if not folder.is_dir():
        return []
    files = [
        p for p in sorted(folder.iterdir(), key=lambda x: x.name.lower())
        if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS
    ]
    return files
