"""Motor de consulta e download de vídeos/áudios e lives ao vivo do YouTube usando yt-dlp + FFmpeg."""

from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from .utils import (
    _creation_flags,
    ensure_binaries_in_path,
    format_bytes,
    format_duration,
    get_unique_output_path,
    load_profiles,
    setup_logger,
)

logger = setup_logger("downloader")

INVALID_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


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
    is_live: bool = False
    live_status: str = ""


@dataclass
class DownloadResult:
    success: bool
    files: list[Path] = field(default_factory=list)
    message: str = ""


ProgressCallback = Callable[[float, str], None]


def _is_playlist_url(url: str) -> bool:
    lowered = url.lower()
    return "/playlist?" in lowered or ("list=" in lowered and "watch?" not in lowered)


def _sanitize_title(name: str, max_len: int = 120) -> str:
    clean = INVALID_WIN_CHARS_RE.sub("_", name).strip(" .")
    clean = re.sub(r"\s+", " ", clean)
    return (clean or "live_youtube")[:max_len].rstrip(" .")


def fetch_video_info(url: str) -> VideoInfo:
    """Busca metadados do vídeo, live ao vivo ou playlist sem baixar a mídia."""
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
            is_live=False,
            live_status="",
        )

    heights: set[int] = set()
    for fmt in info.get("formats") or []:
        h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        if isinstance(h, int) and h >= 144 and vcodec and vcodec != "none":
            heights.add(h)

    sorted_heights = sorted(heights, reverse=True)
    live_status = str(info.get("live_status") or "")
    is_live = bool(info.get("is_live") or live_status == "is_live")

    return VideoInfo(
        url=url,
        title=info.get("title") or "Vídeo sem título",
        uploader=info.get("uploader") or info.get("channel") or "",
        duration=None if is_live else info.get("duration"),
        thumbnail_url=info.get("thumbnail"),
        is_playlist="list=" in url.lower(),
        playlist_count=0,
        available_heights=sorted_heights,
        is_live=is_live,
        live_status=live_status,
    )


def record_live_stream(
    info: dict[str, Any],
    profile: dict[str, Any],
    output_dir: Path,
    ffmpeg_path: str,
    progress_callback: ProgressCallback | None,
    cancel_event: threading.Event | None,
    *,
    live_tag: str = "LIVE",
) -> DownloadResult:
    """Grava uma live em andamento (YouTube, Twitch ou Kick) com progresso real e parada limpa."""
    tipo = profile.get("tipo", "video")
    title = _sanitize_title(info.get("title") or info.get("uploader") or "Live")
    vid_id = _sanitize_title(str(info.get("id") or "live"), max_len=32)

    req = info.get("requested_formats") or [info]
    stream_urls = [f for f in req if f and f.get("url")]
    if not stream_urls:
        return DownloadResult(
            success=False,
            message="Não foi possível localizar o stream ao vivo desta transmissão.",
        )

    if tipo == "audio":
        codec = profile.get("codec_audio", "mp3").lower()
        ext = codec if codec in {"mp3", "m4a", "wav", "flac"} else "mp3"
    else:
        ext = profile.get("container_saida", "mp4").lower()

    output_path = get_unique_output_path(output_dir, f"{title} [{live_tag} {vid_id}]", ext)

    cmd: list[str] = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel", "error",
        "-progress", "pipe:1",
        "-nostats",
        "-y",
    ]

    for f in stream_urls:
        headers = f.get("http_headers") or info.get("http_headers") or {}
        if headers.get("User-Agent"):
            cmd += ["-user_agent", str(headers["User-Agent"])]
        extra_hdrs = []
        for hk in ("Referer", "Origin"):
            if headers.get(hk):
                extra_hdrs.append(f"{hk}: {headers[hk]}")
        if extra_hdrs:
            cmd += ["-headers", "\r\n".join(extra_hdrs) + "\r\n"]
        cmd += ["-i", str(f["url"])]

    if tipo == "audio":
        codec = profile.get("codec_audio", "mp3").lower()
        quality = str(profile.get("qualidade_audio", "320"))
        cmd += ["-vn"]
        if codec == "mp3":
            cmd += ["-c:a", "libmp3lame", "-b:a", f"{quality}k"]
        elif codec == "wav":
            cmd += ["-c:a", "pcm_s16le"]
        elif codec == "flac":
            cmd += ["-c:a", "flac"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
    else:
        if len(stream_urls) >= 2:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd += ["-c", "copy"]
        if ext == "mp4":
            # Filtro aac_adtstoasc corrige áudio AAC vindo de HLS (.m3u8) para MP4,
            # e movflags fragmentado garante arquivo reproduzível mesmo em interrupção brusca.
            cmd += [
                "-bsf:a", "aac_adtstoasc",
                "-movflags", "+frag_keyframe+empty_moov+default_base_moof",
            ]

    cmd.append(str(output_path))
    logger.info("Iniciando gravação ao vivo (%s) em %s", live_tag, output_path.name)

    if progress_callback:
        progress_callback(15.0, "AO VIVO • Conectando ao stream da live...")

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_creation_flags(),
    )

    stop_sent = False

    def _watch_cancel() -> None:
        nonlocal stop_sent
        if not cancel_event:
            return
        while proc.poll() is None:
            if cancel_event.wait(timeout=0.3):
                stop_sent = True
                if progress_callback:
                    progress_callback(95.0, "Finalizando e salvando a gravação da live...")
                try:
                    if proc.stdin:
                        proc.stdin.write("q\n")
                        proc.stdin.flush()
                except Exception:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                break

    watcher = threading.Thread(target=_watch_cancel, daemon=True)
    watcher.start()

    recorded_sec = 0.0
    total_size = 0
    speed_str = ""
    pulse = 15.0

    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key in ("out_time_us", "out_time_ms") and val.isdigit():
            recorded_sec = int(val) / 1_000_000.0
        elif key == "total_size" and val.isdigit():
            total_size = int(val)
        elif key == "speed":
            speed_str = val.strip()
        elif key == "progress" and not stop_sent:
            pulse = 20.0 + ((pulse + 7.0) % 70.0)
            parts = [
                f"AO VIVO • Gravado: {format_duration(recorded_sec)}",
                format_bytes(total_size),
            ]
            if speed_str and speed_str != "N/A":
                parts.append(f"Velocidade: {speed_str}")
            parts.append("Clique em 'Parar e Salvar Live' para encerrar")
            if progress_callback:
                progress_callback(pulse, " • ".join(parts))

    try:
        rc = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = proc.wait()

    err = proc.stderr.read().strip() if proc.stderr else ""

    if output_path.is_file() and output_path.stat().st_size > 0:
        final_size = format_bytes(output_path.stat().st_size)
        msg = (
            f"Live salva com sucesso! ({format_duration(recorded_sec)} • {final_size})"
            if recorded_sec > 0
            else f"Live salva com sucesso! ({final_size})"
        )
        if progress_callback:
            progress_callback(100.0, msg)
        logger.info("Gravação de live concluída: %s (%s)", output_path.name, final_size)
        return DownloadResult(success=True, files=[output_path], message=msg)

    logger.error("Erro ao gravar live (rc=%s): %s", rc, err)
    return DownloadResult(
        success=False,
        files=[],
        message=f"Não foi possível gravar a live: {err or 'stream encerrado sem dados'}",
    )


_record_live_now = record_live_stream


def download_media(
    url: str,
    profile: dict[str, Any],
    output_dir: Path,
    *,
    custom_height: int | None = None,
    download_subtitles: bool = False,
    download_playlist: bool = False,
    use_aria2: bool = False,
    live_from_start: bool = False,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> DownloadResult:
    """Baixa vídeo, áudio, playlist ou live ao vivo usando yt-dlp + FFmpeg."""
    url = url.strip()
    if not url:
        raise ValueError("Informe um link válido do YouTube.")

    output_dir.mkdir(parents=True, exist_ok=True)
    binaries = ensure_binaries_in_path()
    ffmpeg_path = binaries.get("ffmpeg")
    cfg_geral = load_profiles().get("geral", {})

    saved_files: list[Path] = []
    tipo = profile.get("tipo", "video")

    if tipo == "video" and custom_height:
        fmt_expr = (
            f"bestvideo[height<={custom_height}]+bestaudio/"
            f"best[height<={custom_height}]/best"
        )
    else:
        fmt_expr = profile.get("formato_ytdlp", "bestvideo+bestaudio/best")

    # Detecta se o link é uma live em andamento para usar o fluxo dedicado de live
    live_info: dict[str, Any] | None = None
    if not download_playlist and not _is_playlist_url(url):
        probe_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "format": fmt_expr,
        }
        if ffmpeg_path:
            probe_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
        try:
            with yt_dlp.YoutubeDL(probe_opts) as probe_ydl:
                extracted = probe_ydl.extract_info(url, download=False)
                if extracted and (
                    extracted.get("is_live") or extracted.get("live_status") == "is_live"
                ):
                    live_info = extracted
        except Exception:
            live_info = None

    # Modo Live A: Gravar a partir de agora (FFmpeg direto com progresso real e parada limpa)
    if live_info is not None and not live_from_start:
        if not ffmpeg_path:
            return DownloadResult(
                success=False,
                message="FFmpeg não encontrado para gravar a live ao vivo.",
            )
        return _record_live_now(
            live_info,
            profile,
            output_dir,
            ffmpeg_path,
            progress_callback,
            cancel_event,
        )

    is_live_dvr = live_info is not None and live_from_start

    if download_playlist:
        outtmpl = str(
            output_dir
            / "%(playlist_title,title).80B"
            / "%(playlist_index&{} - |)s%(title).120B [%(id)s].%(ext)s"
        )
    elif is_live_dvr:
        outtmpl = str(output_dir / "%(title).120B [LIVE DVR %(id)s].%(ext)s")
    else:
        outtmpl = str(output_dir / "%(title).140B [%(id)s].%(ext)s")

    # Controle de parada limpa para live DVR (permite baixar áudio até o mesmo fragmento do vídeo)
    dvr_state: dict[str, Any] = {
        "stopped_video_frag": None,
        "current_file": None,
        "stream_index": 0,
    }

    def _progress_hook(d: dict[str, Any]) -> None:
        status = d.get("status")
        frag_idx = d.get("fragment_index") or 0
        frag_cnt = d.get("fragment_count") or 0
        filename = d.get("filename")

        if is_live_dvr:
            if filename and filename != dvr_state["current_file"]:
                dvr_state["current_file"] = filename
                dvr_state["stream_index"] += 1

            if cancel_event and cancel_event.is_set():
                if dvr_state["stream_index"] == 1:
                    if dvr_state["stopped_video_frag"] is None:
                        dvr_state["stopped_video_frag"] = max(frag_idx, 1)
                    if progress_callback:
                        progress_callback(90.0, "Parando live DVR e sincronizando áudio...")
                    raise KeyboardInterrupt()
                else:
                    target_frag = dvr_state["stopped_video_frag"] or 1
                    if frag_idx >= target_frag:
                        if progress_callback:
                            progress_callback(96.0, "Unindo vídeo e áudio da live DVR...")
                        raise KeyboardInterrupt()
        else:
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelledError("Download cancelado pelo usuário.")

        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            speed = d.get("speed")
            eta = d.get("eta")

            if is_live_dvr:
                pct = (frag_idx / frag_cnt * 100.0) if frag_cnt > 0 else ((frag_idx % 80) + 10.0)
                parts = [f"AO VIVO (DVR) • Fragmento {frag_idx}" + (f"/{frag_cnt}" if frag_cnt else "")]
                if downloaded > 0:
                    parts.append(format_bytes(downloaded))
                if speed:
                    parts.append(f"{format_bytes(speed)}/s")
                if progress_callback:
                    progress_callback(min(pct, 95.0), " • ".join(parts))
                return

            percent = (downloaded / total * 100.0) if total > 0 else 0.0
            parts = [f"{percent:.1f}%"]
            if total > 0:
                parts.append(f"{format_bytes(downloaded)} / {format_bytes(total)}")
            elif downloaded > 0:
                parts.append(format_bytes(downloaded))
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
        if not is_live_dvr and cancel_event and cancel_event.is_set():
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
        "concurrent_fragment_downloads": 1 if is_live_dvr else 4,
        "retries": 5,
        "fragment_retries": 5,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_postprocessor_hook],
    }

    if is_live_dvr:
        ydl_opts["live_from_start"] = True

    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)

    if use_aria2 and not is_live_dvr and binaries.get("aria2c"):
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
            if codec in {"mp3", "m4a", "flac", "opus"}:
                ydl_opts["writethumbnail"] = True
                postprocessors.append({"key": "EmbedThumbnail"})
    else:
        container = profile.get("container_saida", "mp4")
        ydl_opts["merge_output_format"] = container
        if embed_meta:
            postprocessors.append({"key": "FFmpegMetadata"})
        if download_subtitles and not is_live_dvr:
            langs = cfg_geral.get("idiomas_legendas", ["pt", "pt-BR", "en"])
            ydl_opts["writesubtitles"] = True
            ydl_opts["writeautomaticsub"] = True
            ydl_opts["subtitleslangs"] = langs
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    if postprocessors:
        ydl_opts["postprocessors"] = postprocessors

    logger.info("Iniciando download (%s%s): %s", profile.get("id"), ", live_dvr" if is_live_dvr else "", url)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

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

        msg = "Live (DVR) salva com sucesso!" if is_live_dvr else "Download concluído com sucesso!"
        if progress_callback:
            progress_callback(100.0, msg)

        logger.info("Download concluído: %s", [str(f) for f in saved_files])
        return DownloadResult(
            success=True,
            files=saved_files,
            message=msg,
        )

    except DownloadCancelledError:
        logger.info("Download cancelado pelo usuário.")
        return DownloadResult(success=False, files=[], message="Download cancelado.")
    except KeyboardInterrupt:
        if is_live_dvr and saved_files:
            msg = "Live (DVR) parada e salva com sucesso!"
            if progress_callback:
                progress_callback(100.0, msg)
            return DownloadResult(success=True, files=saved_files, message=msg)
        return DownloadResult(success=False, files=[], message="Download interrompido.")
    except Exception as exc:
        logger.exception("Erro no download: %s", exc)
        return DownloadResult(success=False, files=[], message=f"Erro ao baixar: {exc}")
