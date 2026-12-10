"""Motor de consulta e download de vídeos/áudios do YouTube usando yt-dlp."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from .utils import (
    ensure_binaries_in_path,
    format_bytes,
    format_duration,
    load_profiles,
    setup_logger,
)

logger = setup_logger("downloader")


class DownloadCancelledError(Exception):
    """Exceção lançada quando o usuário cancela um download em andamento."""


@dataclass
class VideoInfo:
    url: str
    title: str
    uploader: str = ""
    duration: float | None = None
    thumbnail_url: str | None = None
    is_playlist: bool = False
    playlist_count: int = 0
    available_heights: list[int] = field(default_factory=list)


@dataclass
class DownloadResult:
    success: bool
    files: list[Path] = field(default_factory=list)
    message: str = ""


ProgressCallback = Callable[[float, str], None]


def _is_playlist_url(url: str) -> bool:
    lowered = url.lower()
    return "/playlist?" in lowered or ("list=" in lowered and "watch?" not in lowered)


def fetch_video_info(url: str) -> VideoInfo:
    """Busca metadados do vídeo ou playlist sem baixar a mídia."""
    url = url.strip()
    if not url:
        raise ValueError("Informe um link válido do YouTube.")

    binaries = ensure_binaries_in_path()
    is_pure_playlist = _is_playlist_url(url)

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": not is_pure_playlist,
        "extract_flat": "in_playlist" if is_pure_playlist else False,
    }
    if binaries.get("ffmpeg"):
        ydl_opts["ffmpeg_location"] = str(Path(binaries["ffmpeg"]).parent)

    logger.info("Buscando informações para: %s", url)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise RuntimeError("Não foi possível obter informações deste link.")

    if info.get("_type") == "playlist" or "entries" in info:
        entries = [e for e in (info.get("entries") or []) if e]
        thumb = info.get("thumbnail")
        if not thumb and entries:
            first = entries[0]
            thumb = first.get("thumbnail") or (
                (first.get("thumbnails") or [{}])[-1].get("url")
            )
        return VideoInfo(
            url=url,
            title=info.get("title") or "Playlist do YouTube",
            uploader=info.get("uploader") or info.get("channel") or "",
            duration=None,
            thumbnail_url=thumb,
            is_playlist=True,
            playlist_count=len(entries),
            available_heights=[],
        )

    heights: set[int] = set()
    for fmt in info.get("formats") or []:
        h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        if isinstance(h, int) and h >= 144 and vcodec and vcodec != "none":
            heights.add(h)

    sorted_heights = sorted(heights, reverse=True)
    return VideoInfo(
        url=url,
        title=info.get("title") or "Vídeo sem título",
        uploader=info.get("uploader") or info.get("channel") or "",
        duration=info.get("duration"),
        thumbnail_url=info.get("thumbnail"),
        is_playlist="list=" in url.lower(),
        playlist_count=0,
        available_heights=sorted_heights,
    )


def download_media(
    url: str,
    profile: dict[str, Any],
    output_dir: Path,
    *,
    custom_height: int | None = None,
    download_subtitles: bool = False,
    download_playlist: bool = False,
    use_aria2: bool = False,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> DownloadResult:
    """Baixa vídeo ou áudio usando yt-dlp com junção automática e metadados."""
    url = url.strip()
    if not url:
        raise ValueError("Informe um link válido do YouTube.")

    output_dir.mkdir(parents=True, exist_ok=True)
    binaries = ensure_binaries_in_path()
    cfg_geral = load_profiles().get("geral", {})

    saved_files: list[Path] = []
    tipo = profile.get("tipo", "video")

    if download_playlist:
        outtmpl = str(
            output_dir
            / "%(playlist_title,title).80B"
            / "%(playlist_index&{} - |)s%(title).120B [%(id)s].%(ext)s"
        )
    else:
        outtmpl = str(output_dir / "%(title).140B [%(id)s].%(ext)s")

    if tipo == "video" and custom_height:
        fmt_expr = (
            f"bestvideo[height<={custom_height}]+bestaudio/"
            f"best[height<={custom_height}]/best"
        )
    else:
        fmt_expr = profile.get("formato_ytdlp", "bestvideo+bestaudio/best")

    def _progress_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelado pelo usuário.")

        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            percent = (downloaded / total * 100.0) if total > 0 else 0.0
            speed = d.get("speed")
            eta = d.get("eta")

            parts = [f"{percent:.1f}%"]
            if total > 0:
                parts.append(f"{format_bytes(downloaded)} / {format_bytes(total)}")
            if speed:
                parts.append(f"{format_bytes(speed)}/s")
            if eta is not None:
                parts.append(f"Restante: {format_duration(eta)}")

            if progress_callback:
                progress_callback(min(percent, 99.0), " • ".join(parts))

        elif status == "finished":
            if progress_callback:
                progress_callback(99.0, "Finalizando e unindo vídeo/áudio...")

    def _postprocessor_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelado pelo usuário.")
        if d.get("status") == "finished":
            filepath = (d.get("info_dict") or {}).get("filepath")
            if filepath:
                p = Path(filepath)
                if p.exists() and p not in saved_files:
                    saved_files.append(p)

    postprocessors: list[dict[str, Any]] = []
    embed_meta = bool(cfg_geral.get("embutir_capa_e_metadados", True))

    ydl_opts: dict[str, Any] = {
        "format": fmt_expr,
        "outtmpl": outtmpl,
        "windowsfilenames": True,
        "noplaylist": not download_playlist,
        "concurrent_fragment_downloads": 4,
        "retries": 5,
        "fragment_retries": 5,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_postprocessor_hook],
    }

    if binaries.get("ffmpeg"):
        ydl_opts["ffmpeg_location"] = str(Path(binaries["ffmpeg"]).parent)

    if use_aria2 and binaries.get("aria2c"):
        conns = int(cfg_geral.get("conexoes_aria2", 8))
        ydl_opts["external_downloader"] = binaries["aria2c"]
        ydl_opts["external_downloader_args"] = {
            "aria2c": ["-x", str(conns), "-s", str(conns), "-k", "1M"]
        }

    if tipo == "audio":
        codec = profile.get("codec_audio", "mp3")
        quality = str(profile.get("qualidade_audio", "320"))
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": quality,
            }
        )
        if embed_meta:
            postprocessors.append({"key": "FFmpegMetadata"})
            # WAV não suporta capa embutida via EmbedThumbnail de forma padrão
            if codec in {"mp3", "m4a", "flac", "opus"}:
                ydl_opts["writethumbnail"] = True
                postprocessors.append({"key": "EmbedThumbnail"})
    else:
        container = profile.get("container_saida", "mp4")
        ydl_opts["merge_output_format"] = container
        if embed_meta:
            postprocessors.append({"key": "FFmpegMetadata"})
        if download_subtitles:
            langs = cfg_geral.get("idiomas_legendas", ["pt", "pt-BR", "en"])
            ydl_opts["writesubtitles"] = True
            ydl_opts["writeautomaticsub"] = True
            ydl_opts["subtitleslangs"] = langs
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    if postprocessors:
        ydl_opts["postprocessors"] = postprocessors

    logger.info("Iniciando download (%s): %s", profile.get("id"), url)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

            # Garante captura do arquivo final mesmo quando não houve pós-processador extra
            if info:
                entries = info.get("entries") if "entries" in info else [info]
                for entry in entries or []:
                    if not entry:
                        continue
                    for req in entry.get("requested_downloads") or []:
                        fp = req.get("filepath")
                        if fp:
                            p = Path(fp)
                            if p.exists() and p not in saved_files:
                                saved_files.append(p)
                    fp_direct = entry.get("filepath") or ydl.prepare_filename(entry)
                    if fp_direct:
                        p = Path(fp_direct)
                        if p.exists() and p not in saved_files:
                            saved_files.append(p)

        if progress_callback:
            progress_callback(100.0, "Download concluído com sucesso!")

        logger.info("Download concluído: %s", [str(f) for f in saved_files])
        return DownloadResult(
            success=True,
            files=saved_files,
            message="Download concluído com sucesso!",
        )

    except DownloadCancelledError:
        logger.info("Download cancelado pelo usuário.")
        return DownloadResult(success=False, files=[], message="Download cancelado.")
    except Exception as exc:
        logger.exception("Erro no download: %s", exc)
        return DownloadResult(success=False, files=[], message=f"Erro ao baixar: {exc}")
