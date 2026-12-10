"""Motor de inspeção (ffprobe) e conversão universal (ffmpeg) com suporte a NVENC."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .utils import (
    _creation_flags,
    check_nvenc_available,
    ensure_binaries_in_path,
    format_duration,
    get_unique_output_path,
    setup_logger,
)

logger = setup_logger("converter")


@dataclass
class MediaInfo:
    path: Path
    duration: float
    size_bytes: int
    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None

    @property
    def has_video(self) -> bool:
        return self.video_codec is not None

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None


@dataclass
class ConversionResult:
    success: bool
    output_path: Path | None = None
    used_fast_copy: bool = False
    used_gpu: bool = False
    message: str = ""


ProgressCallback = Callable[[float, str], None]


def probe_media(file_path: Path) -> MediaInfo:
    """Inspeciona duração real e codecs do arquivo usando ffprobe (somente leitura)."""
    binaries = ensure_binaries_in_path()
    ffprobe = binaries.get("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe não encontrado no computador.")

    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=_creation_flags(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Não foi possível ler o arquivo com ffprobe: {file_path.name}")

    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format") or {}
    duration = float(fmt.get("duration") or 0.0)
    size_bytes = int(fmt.get("size") or file_path.stat().st_size)

    video_codec = None
    audio_codec = None
    width = None
    height = None

    for stream in data.get("streams") or []:
        stype = stream.get("codec_type")
        if stype == "video" and video_codec is None:
            # Ignora capas estáticas (attached_pic) ao detectar vídeo real
            if (stream.get("disposition") or {}).get("attached_pic") == 1:
                continue
            video_codec = stream.get("codec_name")
            width = stream.get("width")
            height = stream.get("height")
        elif stype == "audio" and audio_codec is None:
            audio_codec = stream.get("codec_name")

    return MediaInfo(
        path=file_path,
        duration=duration,
        size_bytes=size_bytes,
        video_codec=video_codec,
        audio_codec=audio_codec,
        width=width,
        height=height,
    )


def can_stream_copy(media: MediaInfo, target_ext: str) -> bool:
    """Verifica se é seguro copiar o fluxo sem re-encodar para o formato de destino."""
    ext = target_ext.lower().lstrip(".")
    if not media.has_video:
        return False
    if ext == "mkv":
        return True
    if ext == "mp4":
        v_ok = media.video_codec in {"h264", "hevc", "av1", "mpeg4"}
        a_ok = media.audio_codec in {None, "aac", "mp3", "ac3", "eac3"}
        return v_ok and a_ok
    return False


def _build_ffmpeg_command(
    ffmpeg: str,
    input_path: Path,
    output_path: Path,
    profile: dict[str, Any],
    media: MediaInfo,
    *,
    fast_copy: bool,
    use_gpu: bool,
) -> tuple[list[str], bool, bool]:
    """Monta o comando do FFmpeg e informa se usará cópia rápida e/ou GPU."""
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-progress", "pipe:1",
        "-nostats",
        "-y",
        "-i", str(input_path),
    ]

    tipo = profile.get("tipo", "video")
    ext = profile.get("extensao", "mp4").lower()

    if tipo == "gif":
        fps = int(profile.get("fps", 12))
        largura = int(profile.get("largura_max", 640))
        vf = (
            f"fps={fps},scale=min({largura}\\,iw):-1:flags=lanczos,"
            "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        )
        cmd += ["-vf", vf, "-loop", "0", str(output_path)]
        return cmd, False, False

    if tipo == "audio":
        cmd += ["-vn"]
        codec_audio = profile.get("codec_audio", "libmp3lame")
        cmd += ["-c:a", codec_audio]
        bitrate = profile.get("bitrate_audio")
        if bitrate:
            cmd += ["-b:a", str(bitrate)]
        for extra in profile.get("extras") or []:
            if extra != "-vn":
                cmd.append(str(extra))
        cmd.append(str(output_path))
        return cmd, False, False

    # Vídeo
    if fast_copy and profile.get("permite_copia_rapida", False) and can_stream_copy(media, ext):
        cmd += ["-c", "copy"]
        if ext == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(output_path))
        return cmd, True, False

    # Re-encode
    gpu_codec = profile.get("codec_video_gpu")
    cpu_codec = profile.get("codec_video_cpu", "libx264")
    crf = str(profile.get("crf_ou_cq", "20"))
    using_gpu = bool(use_gpu and gpu_codec and check_nvenc_available())

    if using_gpu:
        cmd += ["-c:v", gpu_codec, "-preset", "p4", "-cq", crf]
    else:
        cmd += ["-c:v", cpu_codec]
        if cpu_codec == "libx264":
            cmd += ["-preset", "medium", "-crf", crf]
        elif cpu_codec == "libvpx-vp9":
            cmd += ["-crf", crf]

    codec_audio = profile.get("codec_audio", "aac")
    bitrate_audio = profile.get("bitrate_audio", "192k")
    cmd += ["-c:a", codec_audio]
    if bitrate_audio:
        cmd += ["-b:a", str(bitrate_audio)]

    for extra in profile.get("extras") or []:
        cmd.append(str(extra))

    cmd.append(str(output_path))
    return cmd, False, using_gpu


def _run_ffmpeg(
    cmd: list[str],
    duration: float,
    output_path: Path,
    label_mode: str,
    progress_callback: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> tuple[int, str]:
    """Executa o FFmpeg lendo progresso em tempo real com suporte a cancelamento."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_creation_flags(),
    )

    start_time = time.monotonic()
    speed_str = ""

    assert proc.stdout is not None
    for raw_line in proc.stdout:
        if cancel_event and cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            if output_path.exists():
                output_path.unlink(missing_ok=True)
            return -999, "Conversão cancelada pelo usuário."

        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)

        if key == "speed":
            speed_str = val.strip()
        elif key in ("out_time_us", "out_time_ms") and val.isdigit():
            current_sec = int(val) / 1_000_000.0
            if duration > 0:
                percent = min(99.5, (current_sec / duration) * 100.0)
                elapsed = max(time.monotonic() - start_time, 0.1)
                eta = (elapsed / (percent / 100.0) - elapsed) if percent > 1.0 else None
                parts = [f"{percent:.1f}%", label_mode]
                if speed_str and speed_str != "N/A":
                    parts.append(f"Velocidade: {speed_str}")
                if eta is not None:
                    parts.append(f"Restante: {format_duration(eta)}")
                if progress_callback:
                    progress_callback(percent, " • ".join(parts))

    stderr_output = proc.stderr.read() if proc.stderr else ""
    returncode = proc.wait()
    return returncode, stderr_output.strip()


def convert_file(
    input_path: Path,
    output_dir: Path,
    profile: dict[str, Any],
    *,
    fast_copy: bool = True,
    use_gpu: bool = True,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ConversionResult:
    """Converte um arquivo local para o formato escolhido sem alterar o original."""
    if not input_path.is_file():
        return ConversionResult(success=False, message=f"Arquivo não encontrado: {input_path}")

    binaries = ensure_binaries_in_path()
    ffmpeg = binaries.get("ffmpeg")
    if not ffmpeg:
        return ConversionResult(success=False, message="FFmpeg não encontrado no computador.")

    media = probe_media(input_path)
    ext = profile.get("extensao", "mp4")
    output_path = get_unique_output_path(output_dir, input_path.stem, ext)

    cmd, used_fast_copy, used_gpu = _build_ffmpeg_command(
        ffmpeg,
        input_path,
        output_path,
        profile,
        media,
        fast_copy=fast_copy,
        use_gpu=use_gpu,
    )

    mode_label = (
        "Cópia rápida (sem perda)"
        if used_fast_copy
        else ("GPU NVIDIA NVENC" if used_gpu else "Processador (CPU)")
    )
    logger.info("Convertendo %s -> %s (%s)", input_path.name, output_path.name, mode_label)

    rc, err = _run_ffmpeg(cmd, media.duration, output_path, mode_label, progress_callback, cancel_event)

    # Fallback automático para CPU caso a GPU recuse algum vídeo específico
    if rc != 0 and rc != -999 and used_gpu:
        logger.warning("NVENC falhou (%s). Tentando novamente via CPU...", err)
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        cmd, used_fast_copy, used_gpu = _build_ffmpeg_command(
            ffmpeg,
            input_path,
            output_path,
            profile,
            media,
            fast_copy=False,
            use_gpu=False,
        )
        rc, err = _run_ffmpeg(
            cmd, media.duration, output_path, "Processador (CPU - automático)", progress_callback, cancel_event
        )

    if rc == -999:
        return ConversionResult(success=False, message="Conversão cancelada.")

    if rc != 0 or not output_path.exists():
        logger.error("Erro na conversão de %s: %s", input_path.name, err)
        return ConversionResult(
            success=False,
            message=f"Erro ao converter {input_path.name}: {err or 'falha no FFmpeg'}",
        )

    if progress_callback:
        progress_callback(100.0, f"Concluído: {output_path.name}")

    return ConversionResult(
        success=True,
        output_path=output_path,
        used_fast_copy=used_fast_copy,
        used_gpu=used_gpu,
        message=f"Convertido com sucesso para {output_path.name}",
    )
