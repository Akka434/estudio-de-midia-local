"""Motor multiplataforma para Twitch, Kick, TikTok e Instagram.

- Twitch: VODs, Clipes e Lives em andamento (gravação segura FFmpeg com parada limpa).
- Kick: VODs, Clipes e Lives em andamento (yt-dlp + curl_cffi impersonate + FFmpeg).
- TikTok: Vídeos individuais priorizando versão sem marca d'água (yt-dlp + curl_cffi).
- Instagram: Imagens, Carrosséis completos, Vídeos, Reels e Stories (motor híbrido
  gallery-dl + yt-dlp com suporte opcional a cookies.txt 100% local).
"""

from __future__ import annotations

import shutil
import threading
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from .downloader import (
    DownloadCancelledError,
    DownloadResult,
    record_live_stream,
)
from .utils import (
    PROJECT_ROOT,
    ensure_binaries_in_path,
    format_bytes,
    format_duration,
    load_profiles,
    setup_logger,
)

logger = setup_logger("social")

LOCAL_COOKIES_PATH = PROJECT_ROOT / "cookies.txt"

PLATFORM_META: dict[str, dict[str, str]] = {
    "twitch": {
        "label": "Twitch",
        "color": "#9146ff",
        "default_dir": "downloads/Twitch",
    },
    "kick": {
        "label": "Kick",
        "color": "#53fc18",
        "default_dir": "downloads/Kick",
    },
    "tiktok": {
        "label": "TikTok",
        "color": "#ff2d55",
        "default_dir": "downloads/TikTok",
    },
    "instagram": {
        "label": "Instagram",
        "color": "#e1306c",
        "default_dir": "downloads/Instagram",
    },
}

ProgressCallback = Callable[[float, str], None]


@dataclass
class SocialInfo:
    url: str
    platform: str  # "twitch", "kick", "tiktok", "instagram"
    platform_label: str
    content_type: str  # "Live ao vivo", "VOD", "Clipe", "Vídeo TikTok", "Reel", "Post / Carrossel", "Stories"
    title: str
    uploader: str = ""
    duration: float | None = None
    thumbnail_url: str | None = None
    available_heights: list[int] = field(default_factory=list)
    is_live: bool = False
    engine: str = "yt_dlp"  # "yt_dlp", "gallery_dl", "live_ffmpeg"
    needs_cookies_hint: bool = False


@dataclass
class SocialDownloadResult:
    success: bool
    files: list[Path] = field(default_factory=list)
    output_dir: Path | None = None
    message: str = ""


# ------------------------------------------------------------------
# Detecção de plataforma, pastas e gestão local de cookies.txt
# ------------------------------------------------------------------
def detect_platform(url: str) -> str | None:
    """Identifica automaticamente Twitch, Kick, TikTok ou Instagram pela URL."""
    raw = url.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    host = (urllib.parse.urlparse(raw).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]

    if host == "twitch.tv" or host.endswith(".twitch.tv"):
        return "twitch"
    if host == "kick.com" or host.endswith(".kick.com"):
        return "kick"
    if host == "tiktok.com" or host.endswith(".tiktok.com"):
        return "tiktok"
    if host in {"instagram.com", "instagr.am"} or host.endswith(".instagram.com"):
        return "instagram"
    return None


def get_platform_output_dir(platform: str) -> Path:
    """Retorna a pasta de saída da plataforma (ex: downloads/Twitch/) e garante que exista."""
    cfg = load_profiles().get("geral", {})
    pastas = cfg.get("pastas_plataformas") or {}
    default_rel = PLATFORM_META.get(platform, {}).get("default_dir", f"downloads/{platform.title()}")
    rel = pastas.get(platform, default_rel)
    out = (PROJECT_ROOT / rel).resolve()
    out.mkdir(parents=True, exist_ok=True)
    return out


def get_local_cookies_path() -> Path | None:
    """Retorna o caminho do cookies.txt local se existir e não estiver vazio."""
    if LOCAL_COOKIES_PATH.is_file() and LOCAL_COOKIES_PATH.stat().st_size > 0:
        return LOCAL_COOKIES_PATH
    return None


def import_cookies_file(source_path: Path) -> Path:
    """Copia um arquivo cookies.txt (formato Netscape) para uso 100% local."""
    if not source_path.is_file():
        raise FileNotFoundError("Arquivo cookies.txt não encontrado.")
    sample = source_path.read_text(encoding="utf-8", errors="ignore")[:2048]
    if not sample.strip():
        raise ValueError("O arquivo cookies.txt selecionado está vazio.")
    shutil.copy2(source_path, LOCAL_COOKIES_PATH)
    logger.info("Arquivo cookies.txt carregado localmente (%s bytes).", LOCAL_COOKIES_PATH.stat().st_size)
    return LOCAL_COOKIES_PATH


def clear_local_cookies() -> None:
    """Remove o cookies.txt local."""
    if LOCAL_COOKIES_PATH.exists():
        LOCAL_COOKIES_PATH.unlink(missing_ok=True)
        logger.info("Arquivo cookies.txt local removido.")


def _get_impersonate_target() -> Any:
    """Retorna ImpersonateTarget('chrome') quando curl_cffi está instalado."""
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        return ImpersonateTarget("chrome")
    except Exception:
        return None


def _friendly_error_message(platform: str, raw_err: str, has_cookies: bool) -> str:
    low = raw_err.lower()
    if any(k in low for k in ("captcha", "turnstile", "just a moment", "verify you are human")):
        return (
            f"O {PLATFORM_META.get(platform, {}).get('label', platform)} exibiu uma verificação "
            "anti-robô (CAPTCHA) para este link. Tente novamente mais tarde ou use um arquivo "
            "cookies.txt exportado do seu navegador."
        )
    if platform == "instagram" and any(
        k in low for k in ("login", "rate-limit", "401", "403", "empty media", "stories", "private", "cookies")
    ):
        if not has_cookies:
            return (
                "O Instagram exigiu login para acessar este conteúdo (muito comum em Stories, "
                "perfis privados ou carrosséis). Clique em 'Carregar cookies.txt' acima e tente novamente."
            )
        return (
            "O Instagram recusou o acesso mesmo com cookies.txt. Verifique se sua conta segue o perfil "
            "ou exporte um cookies.txt atualizado do navegador."
        )
    if platform == "kick" and ("403" in low or "cloudflare" in low):
        return (
            "O Kick bloqueou temporariamente a conexão (proteção Cloudflare/403). "
            "Tente novamente em instantes ou carregue um cookies.txt do navegador."
        )
    return raw_err


def _classify_instagram_url(url: str) -> str:
    low = url.lower()
    if "/stories/" in low:
        return "stories"
    if "/reel/" in low or "/reels/" in low or "/tv/" in low:
        return "reel"
    if "/p/" in low:
        return "post"
    return "other"


def _classify_twitch_kick_url(url: str, is_live: bool) -> str:
    if is_live:
        return "Live ao vivo"
    low = url.lower()
    if "/clip/" in low or "clips.twitch.tv" in low or "clip=" in low:
        return "Clipe"
    if "/videos/" in low or "/video/" in low:
        return "VOD"
    return "Vídeo"


# ------------------------------------------------------------------
# Consulta de informações
# ------------------------------------------------------------------
def fetch_social_info(url: str, cookies_path: Path | None = None) -> SocialInfo:
    """Consulta metadados de um link de Twitch, Kick, TikTok ou Instagram."""
    url = url.strip()
    platform = detect_platform(url)
    if not platform:
        raise ValueError(
            "Link não reconhecido nesta aba. Cole um link válido da Twitch, Kick, TikTok ou Instagram."
        )

    label = PLATFORM_META[platform]["label"]
    cookies = cookies_path or get_local_cookies_path()
    binaries = ensure_binaries_in_path()

    # Instagram Stories e Posts (/p/) vão direto com orientação para o motor híbrido gallery-dl
    if platform == "instagram":
        ig_kind = _classify_instagram_url(url)
        if ig_kind == "stories":
            return SocialInfo(
                url=url,
                platform="instagram",
                platform_label=label,
                content_type="Stories",
                title="Instagram Stories",
                uploader=url.split("/stories/")[-1].split("/")[0] if "/stories/" in url else "Instagram",
                engine="gallery_dl",
                needs_cookies_hint=(cookies is None),
            )
        if ig_kind == "post":
            # Tenta preview rápido se for vídeo, mas preserva gallery-dl como motor principal (fotos + carrosséis)
            return SocialInfo(
                url=url,
                platform="instagram",
                platform_label=label,
                content_type="Post / Carrossel (Imagens e Vídeos)",
                title="Publicação do Instagram (fotos/carrossel/vídeo)",
                uploader="Instagram",
                engine="gallery_dl",
                needs_cookies_hint=False,
            )

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
    }
    if binaries.get("ffmpeg"):
        ydl_opts["ffmpeg_location"] = str(Path(binaries["ffmpeg"]).parent)
    if platform in {"kick", "tiktok", "instagram"}:
        imp = _get_impersonate_target()
        if imp is not None:
            ydl_opts["impersonate"] = imp
    if cookies and cookies.is_file():
        ydl_opts["cookiefile"] = str(cookies)

    logger.info("Consultando %s: %s", label, url)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        # Para Instagram, mesmo se yt-dlp falhar (ex: post sem vídeo), o gallery-dl ainda pode baixar
        if platform == "instagram":
            return SocialInfo(
                url=url,
                platform="instagram",
                platform_label=label,
                content_type="Post / Reel / Mídia Instagram",
                title="Mídia do Instagram (motor gallery-dl)",
                uploader="Instagram",
                engine="gallery_dl",
                needs_cookies_hint=(cookies is None),
            )
        raise RuntimeError(_friendly_error_message(platform, str(exc), cookies is not None)) from exc

    if not info:
        raise RuntimeError(f"Não foi possível obter informações deste link no {label}.")

    heights: set[int] = set()
    for fmt in info.get("formats") or []:
        h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        if isinstance(h, int) and h >= 144 and vcodec and vcodec != "none":
            heights.add(h)
    sorted_heights = sorted(heights, reverse=True)

    is_live = bool(info.get("is_live") or info.get("live_status") == "is_live")
    if platform in {"twitch", "kick"}:
        ctype = _classify_twitch_kick_url(url, is_live)
    elif platform == "tiktok":
        ctype = "Vídeo TikTok (sem marca d'água)"
    else:
        ctype = "Reel / Vídeo Instagram"

    return SocialInfo(
        url=url,
        platform=platform,
        platform_label=label,
        content_type=ctype,
        title=info.get("title") or info.get("description") or f"Mídia {label}",
        uploader=info.get("uploader") or info.get("channel") or info.get("creator") or "",
        duration=None if is_live else info.get("duration"),
        thumbnail_url=info.get("thumbnail"),
        available_heights=sorted_heights,
        is_live=is_live,
        engine="live_ffmpeg" if is_live else "yt_dlp",
        needs_cookies_hint=False,
    )


# ------------------------------------------------------------------
# Motor gallery-dl para Instagram (Imagens, Carrosséis e Stories)
# ------------------------------------------------------------------
def _download_with_gallery_dl(
    url: str,
    output_dir: Path,
    cookies: Path | None,
    progress_callback: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> SocialDownloadResult:
    """Baixa imagens, carrosséis e Stories do Instagram usando gallery-dl localmente."""
    import gallery_dl
    from gallery_dl import config as gdl_config
    from gallery_dl import job as gdl_job

    output_dir.mkdir(parents=True, exist_ok=True)
    before_files = {p.resolve() for p in output_dir.rglob("*") if p.is_file()}

    if progress_callback:
        progress_callback(15.0, "Instagram • Consultando post/carrossel via gallery-dl...")

    gdl_config.clear()
    gdl_config.set(("extractor",), "base-directory", str(output_dir))
    gdl_config.set(("extractor", "instagram"), "directory", ["{username|subcategory}"])
    gdl_config.set(("extractor", "instagram"), "videos", True)
    gdl_config.set(("extractor", "instagram"), "include", "all")
    if cookies and cookies.is_file():
        gdl_config.set(("extractor", "instagram"), "cookies", str(cookies))

    downloaded_count = 0

    class _TrackedDownloadJob(gdl_job.DownloadJob):
        def handle_url(self, url_media: str, kwdict: dict[str, Any]) -> None:
            nonlocal downloaded_count
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelledError("Download cancelado pelo usuário.")
            downloaded_count += 1
            if progress_callback:
                pct = min(20.0 + downloaded_count * 15.0, 92.0)
                progress_callback(pct, f"Instagram • Baixando mídia {downloaded_count}...")
            super().handle_url(url_media, kwdict)

    try:
        dl_job = _TrackedDownloadJob(url)
        status = dl_job.run()
    except DownloadCancelledError:
        return SocialDownloadResult(success=False, output_dir=output_dir, message="Download cancelado.")
    except Exception as exc:
        msg = _friendly_error_message("instagram", str(exc), cookies is not None)
        return SocialDownloadResult(success=False, output_dir=output_dir, message=msg)

    after_files = sorted(
        [p.resolve() for p in output_dir.rglob("*") if p.is_file() and p.resolve() not in before_files],
        key=lambda p: p.stat().st_mtime,
    )

    if after_files:
        if progress_callback:
            progress_callback(100.0, f"Concluído! {len(after_files)} arquivo(s) salvo(s) em downloads/Instagram/.")
        return SocialDownloadResult(
            success=True,
            files=after_files,
            output_dir=output_dir,
            message=f"Concluído! {len(after_files)} mídia(s) do Instagram baixada(s).",
        )

    if status != 0:
        msg = _friendly_error_message("instagram", f"gallery-dl retornou código {status} (login/cookies)", cookies is not None)
        return SocialDownloadResult(success=False, output_dir=output_dir, message=msg)

    return SocialDownloadResult(
        success=False,
        output_dir=output_dir,
        message=_friendly_error_message("instagram", "empty media / login required", cookies is not None),
    )


# ------------------------------------------------------------------
# Motor principal de download multiplataforma
# ------------------------------------------------------------------
def download_social_media(
    url: str,
    *,
    mode: str = "best_mp4",  # "best_mp4", "1080p", "720p", "audio_mp3"
    cookies_path: Path | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> SocialDownloadResult:
    """Baixa mídia de Twitch, Kick, TikTok ou Instagram na subpasta correspondente."""
    url = url.strip()
    platform = detect_platform(url)
    if not platform:
        return SocialDownloadResult(
            success=False,
            message="Link não reconhecido. Use links da Twitch, Kick, TikTok ou Instagram.",
        )

    output_dir = get_platform_output_dir(platform)
    cookies = cookies_path or get_local_cookies_path()
    binaries = ensure_binaries_in_path()
    ffmpeg_path = binaries.get("ffmpeg")
    label = PLATFORM_META[platform]["label"]

    # 1. Instagram: posts (/p/) e stories (/stories/) usam gallery-dl primeiro (imagens + carrosséis + stories)
    if platform == "instagram":
        ig_kind = _classify_instagram_url(url)
        if ig_kind in {"stories", "post"}:
            gdl_res = _download_with_gallery_dl(url, output_dir, cookies, progress_callback, cancel_event)
            if gdl_res.success or "cancelado" in gdl_res.message.lower():
                return gdl_res
            # Se for um post (/p/) de vídeo público e gallery-dl não baixou, tenta yt-dlp como fallback
            if ig_kind == "stories":
                return gdl_res

    # 2. Monta expressão de formato e perfil
    if mode == "audio_mp3":
        fmt_expr = "bestaudio/best"
        live_profile: dict[str, Any] = {
            "tipo": "audio",
            "codec_audio": "mp3",
            "qualidade_audio": "320",
        }
    elif mode == "1080p":
        fmt_expr = "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
        live_profile = {"tipo": "video", "container_saida": "mp4"}
    elif mode == "720p":
        fmt_expr = "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
        live_profile = {"tipo": "video", "container_saida": "mp4"}
    else:
        if platform == "tiktok":
            # Prioriza automaticamente o stream sem marca d'água no TikTok
            fmt_expr = (
                "bestvideo[format_id!*=watermark][format_note!*=watermark]+bestaudio/"
                "best[format_id!*=watermark][format_note!*=watermark]/"
                "bestvideo+bestaudio/best"
            )
        else:
            fmt_expr = "bestvideo+bestaudio/best"
        live_profile = {"tipo": "video", "container_saida": "mp4"}

    imp = _get_impersonate_target() if platform in {"kick", "tiktok", "instagram"} else None

    # 3. Detecta live ao vivo na Twitch ou Kick para gravar com FFmpeg seguro e parada limpa
    if platform in {"twitch", "kick"}:
        probe_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "format": fmt_expr,
        }
        if ffmpeg_path:
            probe_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
        if imp is not None:
            probe_opts["impersonate"] = imp
        if cookies and cookies.is_file():
            probe_opts["cookiefile"] = str(cookies)

        try:
            with yt_dlp.YoutubeDL(probe_opts) as probe_ydl:
                extracted = probe_ydl.extract_info(url, download=False)
                if extracted and (
                    extracted.get("is_live") or extracted.get("live_status") == "is_live"
                ):
                    if not ffmpeg_path:
                        return SocialDownloadResult(
                            success=False,
                            output_dir=output_dir,
                            message="FFmpeg não encontrado para gravar a live.",
                        )
                    live_res: DownloadResult = record_live_stream(
                        extracted,
                        live_profile,
                        output_dir,
                        ffmpeg_path,
                        progress_callback,
                        cancel_event,
                        live_tag=f"{platform.upper()} LIVE",
                    )
                    return SocialDownloadResult(
                        success=live_res.success,
                        files=live_res.files,
                        output_dir=output_dir,
                        message=live_res.message,
                    )
        except Exception as exc:
            # Se falhar já na consulta da live, reporta mensagem amigável
            return SocialDownloadResult(
                success=False,
                output_dir=output_dir,
                message=_friendly_error_message(platform, str(exc), cookies is not None),
            )

    # 4. Download padrão (VODs, Clipes, TikTok, Instagram Reels) via yt-dlp
    saved_files: list[Path] = []

    def _hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelado pelo usuário.")
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total > 0 else 0.0
            speed = d.get("speed")
            eta = d.get("eta")
            parts = [f"{label} • {pct:.1f}%"]
            if total > 0:
                parts.append(f"{format_bytes(downloaded)} / {format_bytes(total)}")
            elif downloaded > 0:
                parts.append(format_bytes(downloaded))
            if speed:
                parts.append(f"{format_bytes(speed)}/s")
            if eta is not None:
                parts.append(f"Restante: {format_duration(eta)}")
            if progress_callback:
                progress_callback(min(pct, 99.0), " • ".join(parts))
        elif status == "finished":
            if progress_callback:
                progress_callback(99.0, f"{label} • Finalizando arquivo...")

    def _pp_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelado pelo usuário.")
        if d.get("status") == "finished":
            fp = (d.get("info_dict") or {}).get("filepath")
            if fp:
                p = Path(fp)
                if p.exists() and p not in saved_files:
                    saved_files.append(p)

    postprocessors: list[dict[str, Any]] = []
    ydl_opts: dict[str, Any] = {
        "format": fmt_expr,
        "outtmpl": str(output_dir / "%(uploader,channel,creator).40B - %(title).100B [%(id)s].%(ext)s"),
        "windowsfilenames": True,
        "noplaylist": True,
        "concurrent_fragment_downloads": 4,
        "retries": 5,
        "fragment_retries": 5,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_hook],
        "postprocessor_hooks": [_pp_hook],
    }

    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
    if imp is not None:
        ydl_opts["impersonate"] = imp
    if cookies and cookies.is_file():
        ydl_opts["cookiefile"] = str(cookies)

    if mode == "audio_mp3":
        postprocessors.append(
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}
        )
        postprocessors.append({"key": "FFmpegMetadata"})
    else:
        ydl_opts["merge_output_format"] = "mp4"
        postprocessors.append({"key": "FFmpegMetadata"})

    ydl_opts["postprocessors"] = postprocessors

    logger.info("Iniciando download %s (%s): %s", label, mode, url)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info:
                for req in info.get("requested_downloads") or []:
                    fp = req.get("filepath")
                    if fp:
                        p = Path(fp)
                        if p.exists() and p not in saved_files:
                            saved_files.append(p)
                fp_dir = info.get("filepath") or ydl.prepare_filename(info)
                if fp_dir:
                    p = Path(fp_dir)
                    if p.exists() and p not in saved_files:
                        saved_files.append(p)

        if progress_callback:
            progress_callback(100.0, f"Download do {label} concluído!")
        return SocialDownloadResult(
            success=True,
            files=saved_files,
            output_dir=output_dir,
            message=f"Download do {label} concluído com sucesso!",
        )
    except DownloadCancelledError:
        return SocialDownloadResult(success=False, output_dir=output_dir, message="Download cancelado.")
    except Exception as exc:
        # Fallback final para gallery-dl se um Reel/link do Instagram falhar no yt-dlp
        if platform == "instagram":
            logger.info("yt-dlp falhou no Instagram (%s); tentando gallery-dl como fallback...", exc)
            gdl_fallback = _download_with_gallery_dl(url, output_dir, cookies, progress_callback, cancel_event)
            if gdl_fallback.success:
                return gdl_fallback
        logger.warning("Erro no download %s: %s", label, exc)
        return SocialDownloadResult(
            success=False,
            output_dir=output_dir,
            message=_friendly_error_message(platform, str(exc), cookies is not None),
        )
