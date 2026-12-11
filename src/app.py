"""Interface gráfica moderna em tema escuro (CustomTkinter) para Download e Conversão."""

from __future__ import annotations

import ctypes
import io
import os
import threading
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
from PIL import Image

from .converter import ConversionResult, convert_file, probe_media
from .downloader import VideoInfo, download_media, fetch_video_info
from .social import (
    PLATFORM_META,
    SocialDownloadResult,
    SocialInfo,
    clear_local_cookies,
    detect_platform,
    download_social_media,
    fetch_social_info,
    get_local_cookies_path,
    get_platform_output_dir,
    import_cookies_file,
)
from .spotify import (
    SpotifyCollectionInfo,
    SpotifyDownloadResult,
    authorize_spotify_user,
    download_spotify_collection,
    fetch_spotify_info,
    has_spotify_credentials,
    has_spotify_user_auth,
    load_spotify_credentials,
    load_tracks_from_csv,
    save_spotify_credentials,
)
from .utils import (
    check_nvenc_available,
    ensure_binaries_in_path,
    format_bytes,
    format_duration,
    get_icon_path,
    get_project_dir,
    list_input_media_files,
    load_profiles,
    open_folder,
    setup_logger,
)

logger = setup_logger("gui")


class MediaStudioApp(ctk.CTk):
    """Aplicativo local de Download do YouTube e Conversão Universal."""

    def __init__(self) -> None:
        if os.name == "nt":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "EstudioDeMidiaLocal.App.1"
                )
            except Exception:
                pass

        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("Estúdio de Mídia Local — Downloader & Conversor")
        self.geometry("940x700")
        self.minsize(840, 640)

        icon_path = get_icon_path()
        if icon_path is not None:
            try:
                self.iconbitmap(str(icon_path))
                # CustomTkinter reaplica o ícone padrão logo após o init; reforçamos o nosso
                self.after(200, lambda p=str(icon_path): self._apply_window_icon(p))
            except Exception:
                pass

        self.binaries = ensure_binaries_in_path()
        self.nvenc_available = check_nvenc_available()
        self.config_data = load_profiles()
        self.download_profiles: list[dict[str, Any]] = self.config_data.get("perfis_download", [])
        self.convert_profiles: list[dict[str, Any]] = self.config_data.get("perfis_conversao", [])

        self.downloads_dir = get_project_dir("pasta_downloads", "downloads")
        self.spotify_dir = self.downloads_dir / "Spotify"
        self.spotify_dir.mkdir(parents=True, exist_ok=True)
        self.entrada_dir = get_project_dir("pasta_entrada", "entrada")
        self.convertidos_dir = get_project_dir("pasta_convertidos", "convertidos")

        # Estado da Aba 1 (Downloader YouTube)
        self.current_video_info: VideoInfo | None = None
        self.dl_option_map: dict[str, tuple[dict[str, Any], int | None]] = {}
        self.dl_cancel_event = threading.Event()
        self.dl_running = False
        self.dl_is_live_active = False
        self.thumb_ctk_image: ctk.CTkImage | None = None

        # Estado da Aba 2 (Spotify)
        self.current_spotify_info: SpotifyCollectionInfo | None = None
        self.sp_cancel_event = threading.Event()
        self.sp_running = False
        self.sp_thumb_ctk_image: ctk.CTkImage | None = None
        self.sp_formats: dict[str, tuple[str, str]] = {
            "MP3 (320 kbps — Padrão universal)": ("mp3", "320"),
            "M4A (AAC Alta Qualidade)": ("m4a", "0"),
            "FLAC (Áudio sem perda)": ("flac", "0"),
            "WAV (Sem compressão)": ("wav", "0"),
        }

        # Estado da Aba 3 (Redes & Lives: Twitch, Kick, TikTok, Instagram)
        self.current_social_info: SocialInfo | None = None
        self.soc_cancel_event = threading.Event()
        self.soc_running = False
        self.soc_is_live_active = False
        self.soc_thumb_ctk_image: ctk.CTkImage | None = None
        self.soc_modes: dict[str, str] = {
            "Melhor qualidade (MP4 — sem marca d'água no TikTok / fotos originais no IG)": "best_mp4",
            "Full HD 1080p (MP4)": "1080p",
            "HD 720p (MP4)": "720p",
            "Apenas Áudio — MP3 (320 kbps)": "audio_mp3",
        }

        # Estado da Aba 4 (Conversor)
        self.selected_files: list[Path] = []
        self.conv_profile_map: dict[str, dict[str, Any]] = {
            p["nome"]: p for p in self.convert_profiles
        }
        self.conv_cancel_event = threading.Event()
        self.conv_running = False

        self._build_ui()
        self._load_entrada_files(silent=True)

    def _apply_window_icon(self, icon_str: str) -> None:
        try:
            self.iconbitmap(icon_str)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Construção geral da interface
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Cabeçalho
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)

        title_lbl = ctk.CTkLabel(
            header,
            text="Estúdio de Mídia Local",
            font=ctk.CTkFont(size=22, weight="bold"),
        )
        title_lbl.grid(row=0, column=0, sticky="w")

        hw_text = (
            "GPU NVIDIA NVENC pronta" if self.nvenc_available else "Modo Processador (CPU)"
        )
        hw_color = "#1f6f43" if self.nvenc_available else "#3b4252"
        hw_badge = ctk.CTkLabel(
            header,
            text=f"  {hw_text}  ",
            fg_color=hw_color,
            corner_radius=8,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        hw_badge.grid(row=0, column=1, sticky="e")

        # Abas principais
        self.tabs = ctk.CTkTabview(self, corner_radius=12)
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 18))

        self.tab_dl = self.tabs.add("Downloader YouTube")
        self.tab_soc = self.tabs.add("Redes & Lives")
        self.tab_sp = self.tabs.add("Spotify (Músicas & Playlists)")
        self.tab_conv = self.tabs.add("Conversor Universal")

        self._build_downloader_tab()
        self._build_social_tab()
        self._build_spotify_tab()
        self._build_converter_tab()

    # ------------------------------------------------------------------
    # ABA 1: Downloader YouTube
    # ------------------------------------------------------------------
    def _build_downloader_tab(self) -> None:
        tab = self.tab_dl
        tab.grid_columnconfigure(0, weight=1)

        # Linha 0: Campo de link + botões
        url_frame = ctk.CTkFrame(tab, fg_color="transparent")
        url_frame.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        url_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            url_frame,
            text="Link do vídeo ou playlist do YouTube:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

        self.url_entry = ctk.CTkEntry(
            url_frame,
            placeholder_text="Cole aqui o link (ex: https://www.youtube.com/watch?v=...)",
            height=38,
        )
        self.url_entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))

        self.btn_paste = ctk.CTkButton(
            url_frame,
            text="Colar",
            width=80,
            height=38,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=self._paste_url,
        )
        self.btn_paste.grid(row=1, column=1, padx=(0, 8))

        self.btn_fetch = ctk.CTkButton(
            url_frame,
            text="Buscar Informações",
            width=160,
            height=38,
            command=self._on_fetch_info,
        )
        self.btn_fetch.grid(row=1, column=2)

        # Linha 1: Cartão de informações do vídeo
        info_card = ctk.CTkFrame(tab, corner_radius=10)
        info_card.grid(row=1, column=0, sticky="ew", padx=12, pady=8)
        info_card.grid_columnconfigure(1, weight=1)

        self.thumb_label = ctk.CTkLabel(
            info_card,
            text="Sem miniatura",
            width=210,
            height=118,
            fg_color="#1b1e24",
            corner_radius=8,
            text_color="#888f9a",
        )
        self.thumb_label.grid(row=0, column=0, rowspan=3, padx=12, pady=12)

        self.info_title_lbl = ctk.CTkLabel(
            info_card,
            text="Cole um link e clique em 'Buscar Informações' (ou baixe direto).",
            font=ctk.CTkFont(size=15, weight="bold"),
            justify="left",
            wraplength=560,
        )
        self.info_title_lbl.grid(row=0, column=1, sticky="nw", padx=(4, 12), pady=(14, 4))

        self.info_meta_lbl = ctk.CTkLabel(
            info_card,
            text="Duração: --:--  •  Canal: --",
            font=ctk.CTkFont(size=12),
            text_color="#a3acb9",
            justify="left",
        )
        self.info_meta_lbl.grid(row=1, column=1, sticky="nw", padx=(4, 12), pady=2)

        self.info_res_lbl = ctk.CTkLabel(
            info_card,
            text="Resoluções detectadas: aguardando consulta",
            font=ctk.CTkFont(size=12),
            text_color="#88c0d0",
            justify="left",
            wraplength=560,
        )
        self.info_res_lbl.grid(row=2, column=1, sticky="nw", padx=(4, 12), pady=(2, 12))

        # Linha 2: Opções de qualidade e checkboxes
        opts_frame = ctk.CTkFrame(tab, corner_radius=10)
        opts_frame.grid(row=2, column=0, sticky="ew", padx=12, pady=8)
        opts_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opts_frame,
            text="Qualidade / Formato:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=12)

        self.dl_quality_var = ctk.StringVar()
        self.dl_quality_menu = ctk.CTkOptionMenu(
            opts_frame,
            variable=self.dl_quality_var,
            values=["Carregando..."],
            height=34,
        )
        self.dl_quality_menu.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=12)
        self._refresh_download_options(available_heights=None)

        checks_frame = ctk.CTkFrame(opts_frame, fg_color="transparent")
        checks_frame.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))

        self.var_subtitles = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            checks_frame,
            text="Baixar legendas embutidas (PT/EN)",
            variable=self.var_subtitles,
        ).pack(side="left", padx=(0, 20))

        self.var_playlist = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            checks_frame,
            text="Baixar playlist inteira",
            variable=self.var_playlist,
        ).pack(side="left", padx=(0, 20))

        self.var_aria2 = ctk.BooleanVar(value=False)
        aria2_state = "normal" if self.binaries.get("aria2c") else "disabled"
        ctk.CTkCheckBox(
            checks_frame,
            text="Acelerar com aria2 (opcional)",
            variable=self.var_aria2,
            state=aria2_state,
        ).pack(side="left", padx=(0, 20))

        self.var_live_from_start = ctk.BooleanVar(value=False)
        self.chk_live_dvr = ctk.CTkCheckBox(
            checks_frame,
            text="Baixar live desde o início (DVR)",
            variable=self.var_live_from_start,
        )
        self.chk_live_dvr.pack(side="left")

        # Linha 3: Barra de progresso e status
        prog_frame = ctk.CTkFrame(tab, fg_color="transparent")
        prog_frame.grid(row=3, column=0, sticky="ew", padx=12, pady=(10, 6))
        prog_frame.grid_columnconfigure(0, weight=1)

        self.dl_progress = ctk.CTkProgressBar(prog_frame, height=16)
        self.dl_progress.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.dl_progress.set(0)

        self.dl_status_lbl = ctk.CTkLabel(
            prog_frame,
            text="Pronto para baixar. Os arquivos serão salvos na pasta downloads/.",
            font=ctk.CTkFont(size=12),
            text_color="#c0c6d0",
        )
        self.dl_status_lbl.grid(row=1, column=0, sticky="w")

        # Linha 4: Botões de ação
        actions = ctk.CTkFrame(tab, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=12, pady=(10, 12))

        self.btn_download = ctk.CTkButton(
            actions,
            text="Baixar Agora",
            height=42,
            width=180,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#238636",
            hover_color="#2ea043",
            command=self._on_start_download,
        )
        self.btn_download.pack(side="left", padx=(0, 10))

        self.btn_dl_cancel = ctk.CTkButton(
            actions,
            text="Cancelar",
            height=42,
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
            state="disabled",
            command=self._on_cancel_download,
        )
        self.btn_dl_cancel.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            actions,
            text="Abrir pasta downloads/",
            height=42,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=lambda: open_folder(self.downloads_dir),
        ).pack(side="right")

    def _refresh_download_options(self, available_heights: list[int] | None) -> None:
        self.dl_option_map.clear()
        labels: list[str] = []

        base_video_profile = next(
            (p for p in self.download_profiles if p.get("tipo") == "video"),
            {"id": "melhor_mp4", "tipo": "video", "container_saida": "mp4"},
        )

        # Adiciona resoluções reais detectadas primeiro, se houver
        if available_heights:
            standard_targets = [2160, 1440, 1080, 720, 480, 360]
            added_heights: list[int] = []
            for h in available_heights:
                if h in standard_targets and h not in added_heights:
                    added_heights.append(h)
            for h in added_heights:
                tag = "4K " if h >= 2160 else ("2K " if h >= 1440 else "")
                label = f"Resolução do vídeo: {tag}{h}p (MP4)"
                self.dl_option_map[label] = (base_video_profile, h)
                labels.append(label)

        # Adiciona todos os perfis de perfis.json
        for prof in self.download_profiles:
            label = prof["nome"]
            self.dl_option_map[label] = (prof, None)
            labels.append(label)

        self.dl_quality_menu.configure(values=labels)
        if labels:
            self.dl_quality_var.set(labels[0])

    def _paste_url(self) -> None:
        try:
            text = self.clipboard_get().strip()
            if text:
                self.url_entry.delete(0, "end")
                self.url_entry.insert(0, text)
        except Exception:
            pass

    def _on_fetch_info(self) -> None:
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole um link do YouTube antes de buscar informações.")
            return

        self.btn_fetch.configure(state="disabled", text="Buscando...")
        self.dl_status_lbl.configure(text="Consultando informações do vídeo no YouTube...")

        def _worker() -> None:
            try:
                info = fetch_video_info(url)
                pil_img = None
                if info.thumbnail_url:
                    try:
                        with urllib.request.urlopen(info.thumbnail_url, timeout=10) as resp:
                            raw = resp.read()
                        pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
                        pil_img.thumbnail((210, 118))
                    except Exception:
                        pil_img = None

                self.after(0, lambda: self._apply_video_info(info, pil_img))
            except Exception as exc:
                msg = str(exc)
                self.after(0, lambda: self._on_fetch_error(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_video_info(self, info: VideoInfo, pil_img: Image.Image | None) -> None:
        self.current_video_info = info
        self.btn_fetch.configure(state="normal", text="Buscar Informações")

        self.info_title_lbl.configure(text=info.title)
        if info.is_playlist and info.playlist_count > 0:
            self.info_meta_lbl.configure(
                text=f"Playlist com {info.playlist_count} vídeo(s)  •  Canal: {info.uploader or '--'}",
                text_color="#a3acb9",
            )
            self.var_playlist.set(True)
            self.info_res_lbl.configure(
                text="Escolha um perfil abaixo para baixar todos os itens da playlist."
            )
            self.btn_download.configure(text="Baixar Agora")
        elif info.is_live:
            self.info_meta_lbl.configure(
                text=f"AO VIVO AGORA  •  Canal: {info.uploader or '--'}",
                text_color="#f87171",
            )
            res_txt = (
                ", ".join(f"{h}p" for h in info.available_heights[:8])
                if info.available_heights
                else "melhor disponível"
            )
            self.info_res_lbl.configure(
                text=f"Resoluções ao vivo: {res_txt}  •  Você pode gravar a partir de agora ou marcar 'desde o início (DVR)'"
            )
            self.btn_download.configure(text="Gravar Live")
        else:
            dur = format_duration(info.duration)
            self.info_meta_lbl.configure(
                text=f"Duração: {dur}  •  Canal: {info.uploader or '--'}",
                text_color="#a3acb9",
            )
            if info.available_heights:
                res_txt = ", ".join(f"{h}p" for h in info.available_heights[:8])
                self.info_res_lbl.configure(text=f"Resoluções disponíveis: {res_txt}")
            else:
                self.info_res_lbl.configure(text="Resoluções: melhor qualidade disponível")
            self.btn_download.configure(text="Baixar Agora")

        if pil_img is not None:
            self.thumb_ctk_image = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=pil_img.size)
            self.thumb_label.configure(image=self.thumb_ctk_image, text="")
        else:
            self.thumb_label.configure(image=None, text="Sem miniatura")

        self._refresh_download_options(info.available_heights)
        if info.is_live:
            self.dl_status_lbl.configure(
                text="Live detectada! Clique em 'Gravar Live' e, quando quiser terminar, clique em 'Parar e Salvar Live'."
            )
        else:
            self.dl_status_lbl.configure(
                text="Informações carregadas! Escolha a qualidade e clique em Baixar Agora."
            )

    def _on_fetch_error(self, msg: str) -> None:
        self.btn_fetch.configure(state="normal", text="Buscar Informações")
        self.dl_status_lbl.configure(text=f"Não foi possível consultar o link: {msg}")
        messagebox.showerror("Erro ao consultar", f"Não foi possível buscar informações do link:\n\n{msg}")

    def _on_start_download(self) -> None:
        if self.dl_running:
            return
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole um link do YouTube para baixar.")
            return

        selected_label = self.dl_quality_var.get()
        profile, custom_height = self.dl_option_map.get(
            selected_label, (self.download_profiles[0], None)
        )

        self.dl_running = True
        self.dl_is_live_active = bool(
            self.current_video_info
            and self.current_video_info.url == url
            and self.current_video_info.is_live
        )
        self.dl_cancel_event.clear()
        self.btn_download.configure(state="disabled")
        self.btn_fetch.configure(state="disabled")
        if self.dl_is_live_active:
            self.btn_dl_cancel.configure(
                state="normal",
                text="Parar e Salvar Live",
                width=165,
                fg_color="#d97706",
                hover_color="#b45309",
            )
        else:
            self.btn_dl_cancel.configure(
                state="normal",
                text="Cancelar",
                width=110,
                fg_color="#a12b2b",
                hover_color="#c0392b",
            )
        self.dl_progress.set(0)
        self.dl_status_lbl.configure(
            text="Conectando à live ao vivo..." if self.dl_is_live_active else "Preparando download..."
        )

        def _on_progress(percent: float, status_text: str) -> None:
            self.after(0, lambda: self._update_dl_progress(percent, status_text))

        def _worker() -> None:
            result = download_media(
                url,
                profile,
                self.downloads_dir,
                custom_height=custom_height,
                download_subtitles=self.var_subtitles.get(),
                download_playlist=self.var_playlist.get(),
                use_aria2=self.var_aria2.get(),
                live_from_start=self.var_live_from_start.get(),
                progress_callback=_on_progress,
                cancel_event=self.dl_cancel_event,
            )
            self.after(0, lambda: self._on_download_finished(result))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_dl_progress(self, percent: float, text: str) -> None:
        if text.startswith("AO VIVO") and not self.dl_is_live_active:
            self.dl_is_live_active = True
            self.btn_dl_cancel.configure(
                text="Parar e Salvar Live",
                width=165,
                fg_color="#d97706",
                hover_color="#b45309",
            )
        self.dl_progress.set(max(0.0, min(1.0, percent / 100.0)))
        self.dl_status_lbl.configure(text=text)

    def _on_cancel_download(self) -> None:
        if self.dl_running:
            self.dl_cancel_event.set()
            if self.dl_is_live_active:
                self.dl_status_lbl.configure(text="Parando gravação e salvando a live...")
            else:
                self.dl_status_lbl.configure(text="Cancelando download...")

    def _on_download_finished(self, result: Any) -> None:
        self.dl_running = False
        self.dl_is_live_active = False
        self.btn_download.configure(state="normal")
        self.btn_fetch.configure(state="normal")
        self.btn_dl_cancel.configure(
            state="disabled",
            text="Cancelar",
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
        )

        if result.success:
            self.dl_progress.set(1.0)
            names = ", ".join(p.name for p in result.files[:3])
            extra = f" (+{len(result.files) - 3})" if len(result.files) > 3 else ""
            self.dl_status_lbl.configure(
                text=f"Concluído! Salvo em downloads/: {names}{extra}" if names else result.message
            )
            messagebox.showinfo("Download concluído", f"{result.message}\n\nSalvo em: {self.downloads_dir}")
        else:
            self.dl_progress.set(0)
            self.dl_status_lbl.configure(text=result.message)
            if "cancelado" not in result.message.lower():
                messagebox.showerror("Erro no download", result.message)

    # ------------------------------------------------------------------
    # ABA 2: Redes & Lives (Twitch, Kick, TikTok e Instagram)
    # ------------------------------------------------------------------
    def _build_social_tab(self) -> None:
        tab = self.tab_soc
        tab.grid_columnconfigure(0, weight=1)

        # Linha 0: Selo da plataforma detectada + controle opcional de cookies.txt (100% local)
        top_bar = ctk.CTkFrame(tab, corner_radius=10)
        top_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        top_bar.grid_columnconfigure(1, weight=1)

        self.soc_platform_badge = ctk.CTkLabel(
            top_bar,
            text="  Twitch • Kick • TikTok • Instagram  ",
            fg_color="#3b4252",
            corner_radius=8,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.soc_platform_badge.grid(row=0, column=0, sticky="w", padx=(12, 10), pady=8)

        self.soc_cookies_lbl = ctk.CTkLabel(
            top_bar,
            text="",
            font=ctk.CTkFont(size=11),
            justify="right",
        )
        self.soc_cookies_lbl.grid(row=0, column=1, sticky="e", padx=(0, 8), pady=8)

        ctk.CTkButton(
            top_bar,
            text="Carregar cookies.txt",
            height=28,
            width=140,
            fg_color="#3b4252",
            hover_color="#4c566a",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_load_cookies,
        ).grid(row=0, column=2, padx=(0, 6), pady=8)

        self.btn_soc_clear_cookies = ctk.CTkButton(
            top_bar,
            text="Limpar",
            height=28,
            width=64,
            fg_color="#4c3338",
            hover_color="#6b444c",
            font=ctk.CTkFont(size=11),
            command=self._on_clear_cookies,
        )
        self.btn_soc_clear_cookies.grid(row=0, column=3, padx=(0, 12), pady=8)
        self._refresh_cookies_status()

        # Linha 1: Campo de link + botões
        url_frame = ctk.CTkFrame(tab, fg_color="transparent")
        url_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 6))
        url_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            url_frame,
            text="Link de vídeo, live, clipe, carrossel ou story (Twitch, Kick, TikTok ou Instagram):",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

        self.soc_url_entry = ctk.CTkEntry(
            url_frame,
            placeholder_text="Cole aqui (ex: twitch.tv/..., kick.com/..., tiktok.com/..., instagram.com/...)",
            height=38,
        )
        self.soc_url_entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.soc_url_entry.bind("<KeyRelease>", lambda _e: self._update_social_platform_badge())

        ctk.CTkButton(
            url_frame,
            text="Colar",
            width=80,
            height=38,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=self._paste_social_url,
        ).grid(row=1, column=1, padx=(0, 8))

        self.btn_soc_fetch = ctk.CTkButton(
            url_frame,
            text="Buscar Informações",
            width=160,
            height=38,
            command=self._on_fetch_social,
        )
        self.btn_soc_fetch.grid(row=1, column=2)

        # Linha 2: Cartão de informações
        info_card = ctk.CTkFrame(tab, corner_radius=10)
        info_card.grid(row=2, column=0, sticky="ew", padx=12, pady=8)
        info_card.grid_columnconfigure(1, weight=1)

        self.soc_thumb_label = ctk.CTkLabel(
            info_card,
            text="Redes & Lives",
            width=190,
            height=112,
            fg_color="#1b1e24",
            corner_radius=8,
            text_color="#888f9a",
        )
        self.soc_thumb_label.grid(row=0, column=0, rowspan=3, padx=12, pady=12)

        self.soc_title_lbl = ctk.CTkLabel(
            info_card,
            text="Cole um link da Twitch, Kick, TikTok ou Instagram para começar.",
            font=ctk.CTkFont(size=15, weight="bold"),
            justify="left",
            wraplength=580,
        )
        self.soc_title_lbl.grid(row=0, column=1, sticky="nw", padx=(4, 12), pady=(14, 4))

        self.soc_meta_lbl = ctk.CTkLabel(
            info_card,
            text="Plataforma: detecção automática  •  Destino: downloads/<Plataforma>/",
            font=ctk.CTkFont(size=12),
            text_color="#a3acb9",
            justify="left",
        )
        self.soc_meta_lbl.grid(row=1, column=1, sticky="nw", padx=(4, 12), pady=2)

        self.soc_hint_lbl = ctk.CTkLabel(
            info_card,
            text="Suporta VODs, Clipes e Lives ao vivo (Twitch/Kick), TikTok sem marca d'água e Fotos/Carrosséis/Reels/Stories (Instagram).",
            font=ctk.CTkFont(size=12),
            text_color="#88c0d0",
            justify="left",
            wraplength=580,
        )
        self.soc_hint_lbl.grid(row=2, column=1, sticky="nw", padx=(4, 12), pady=(2, 12))

        # Linha 3: Seletor de qualidade / formato
        opts_frame = ctk.CTkFrame(tab, corner_radius=10)
        opts_frame.grid(row=3, column=0, sticky="ew", padx=12, pady=8)
        opts_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opts_frame,
            text="Qualidade / Formato:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=12)

        mode_names = list(self.soc_modes.keys())
        self.soc_mode_var = ctk.StringVar(value=mode_names[0])
        ctk.CTkOptionMenu(
            opts_frame,
            variable=self.soc_mode_var,
            values=mode_names,
            height=34,
        ).grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=12)

        # Linha 4: Barra de progresso e status
        prog_frame = ctk.CTkFrame(tab, fg_color="transparent")
        prog_frame.grid(row=4, column=0, sticky="ew", padx=12, pady=(8, 6))
        prog_frame.grid_columnconfigure(0, weight=1)

        self.soc_progress = ctk.CTkProgressBar(prog_frame, height=16)
        self.soc_progress.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.soc_progress.set(0)

        self.soc_status_lbl = ctk.CTkLabel(
            prog_frame,
            text="Pronto. Cada plataforma salva automaticamente na sua pasta em downloads/.",
            font=ctk.CTkFont(size=12),
            text_color="#c0c6d0",
        )
        self.soc_status_lbl.grid(row=1, column=0, sticky="w")

        # Linha 5: Botões de ação
        actions = ctk.CTkFrame(tab, fg_color="transparent")
        actions.grid(row=5, column=0, sticky="ew", padx=12, pady=(8, 12))

        self.btn_soc_download = ctk.CTkButton(
            actions,
            text="Baixar Agora",
            height=42,
            width=180,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#238636",
            hover_color="#2ea043",
            command=self._on_start_social_download,
        )
        self.btn_soc_download.pack(side="left", padx=(0, 10))

        self.btn_soc_cancel = ctk.CTkButton(
            actions,
            text="Cancelar",
            height=42,
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
            state="disabled",
            command=self._on_cancel_social,
        )
        self.btn_soc_cancel.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            actions,
            text="Abrir pasta da plataforma",
            height=42,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=self._open_current_social_folder,
        ).pack(side="right")

    def _refresh_cookies_status(self) -> None:
        ck = get_local_cookies_path()
        if ck is not None:
            self.soc_cookies_lbl.configure(
                text="cookies.txt ativo (100% local)",
                text_color="#4ade80",
            )
            self.btn_soc_clear_cookies.configure(state="normal")
        else:
            self.soc_cookies_lbl.configure(
                text="cookies.txt: opcional (para Stories/IG privado)",
                text_color="#a3acb9",
            )
            self.btn_soc_clear_cookies.configure(state="disabled")

    def _on_load_cookies(self) -> None:
        path = filedialog.askopenfilename(
            title="Selecione seu arquivo cookies.txt (formato Netscape, uso 100% local)",
            filetypes=[("Arquivo de Cookies (*.txt)", "*.txt"), ("Todos os arquivos", "*.*")],
        )
        if not path:
            return
        try:
            import_cookies_file(Path(path))
            self._refresh_cookies_status()
            messagebox.showinfo(
                "cookies.txt carregado",
                "Arquivo cookies.txt salvo apenas localmente neste computador.\n"
                "Agora você já pode baixar Stories e posts autenticados do Instagram.",
            )
        except Exception as exc:
            messagebox.showerror("Erro ao carregar cookies.txt", str(exc))

    def _on_clear_cookies(self) -> None:
        clear_local_cookies()
        self._refresh_cookies_status()
        self.soc_status_lbl.configure(text="Arquivo cookies.txt local removido.")

    def _update_social_platform_badge(self) -> None:
        plat = detect_platform(self.soc_url_entry.get())
        if plat and plat in PLATFORM_META:
            meta = PLATFORM_META[plat]
            txt_color = "#0b1410" if plat == "kick" else "#ffffff"
            self.soc_platform_badge.configure(
                text=f"  {meta['label']} detectado  ",
                fg_color=meta["color"],
                text_color=txt_color,
            )
        else:
            self.soc_platform_badge.configure(
                text="  Twitch • Kick • TikTok • Instagram  ",
                fg_color="#3b4252",
                text_color="#e5e7eb",
            )

    def _paste_social_url(self) -> None:
        try:
            text = self.clipboard_get().strip()
            if text:
                self.soc_url_entry.delete(0, "end")
                self.soc_url_entry.insert(0, text)
                self._update_social_platform_badge()
        except Exception:
            pass

    def _open_current_social_folder(self) -> None:
        plat = detect_platform(self.soc_url_entry.get())
        if plat:
            open_folder(get_platform_output_dir(plat))
        else:
            open_folder(self.downloads_dir)

    def _on_fetch_social(self) -> None:
        url = self.soc_url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole um link da Twitch, Kick, TikTok ou Instagram.")
            return
        self._update_social_platform_badge()
        self.btn_soc_fetch.configure(state="disabled", text="Buscando...")
        self.soc_status_lbl.configure(text="Consultando informações da mídia...")

        def _worker() -> None:
            try:
                info = fetch_social_info(url)
                pil_img = None
                if info.thumbnail_url:
                    try:
                        req = urllib.request.Request(
                            info.thumbnail_url,
                            headers={"User-Agent": "Mozilla/5.0"},
                        )
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            raw = resp.read()
                        pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
                        pil_img.thumbnail((190, 112))
                    except Exception:
                        pil_img = None
                self.after(0, lambda: self._apply_social_info(info, pil_img))
            except Exception as exc:
                msg = str(exc)
                self.after(0, lambda: self._on_fetch_social_error(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_social_info(self, info: SocialInfo, pil_img: Image.Image | None) -> None:
        self.current_social_info = info
        self.btn_soc_fetch.configure(state="normal", text="Buscar Informações")
        self._update_social_platform_badge()

        self.soc_title_lbl.configure(text=info.title)
        if info.is_live:
            self.soc_meta_lbl.configure(
                text=f"AO VIVO AGORA ({info.platform_label})  •  Canal: {info.uploader or '--'}",
                text_color="#f87171",
            )
            self.soc_hint_lbl.configure(
                text="Live em andamento detectada! Clique em 'Gravar Live' e use 'Parar e Salvar Live' quando quiser encerrar.",
                text_color="#fbbf24",
            )
            self.btn_soc_download.configure(text="Gravar Live")
        else:
            dur = f"  •  Duração: {format_duration(info.duration)}" if info.duration else ""
            uploader = f"  •  Autor: {info.uploader}" if info.uploader else ""
            self.soc_meta_lbl.configure(
                text=f"{info.platform_label} ({info.content_type}){uploader}{dur}",
                text_color="#a3acb9",
            )
            if info.needs_cookies_hint:
                self.soc_hint_lbl.configure(
                    text="Atenção: Stories do Instagram normalmente exigem login. Clique em 'Carregar cookies.txt' acima antes de baixar.",
                    text_color="#fbbf24",
                )
            elif info.available_heights:
                res_txt = ", ".join(f"{h}p" for h in info.available_heights[:6])
                self.soc_hint_lbl.configure(
                    text=f"Resoluções detectadas: {res_txt}  •  Destino: downloads/{info.platform_label}/",
                    text_color="#88c0d0",
                )
            else:
                self.soc_hint_lbl.configure(
                    text=f"Pronto para baixar! Destino: downloads/{info.platform_label}/",
                    text_color="#4ade80",
                )
            self.btn_soc_download.configure(text="Baixar Agora")

        if pil_img is not None:
            self.soc_thumb_ctk_image = ctk.CTkImage(
                light_image=pil_img, dark_image=pil_img, size=pil_img.size
            )
            self.soc_thumb_label.configure(image=self.soc_thumb_ctk_image, text="")
        else:
            self.soc_thumb_label.configure(image=None, text=info.platform_label)

        self.soc_status_lbl.configure(text="Informações carregadas! Clique no botão verde para iniciar.")

    def _on_fetch_social_error(self, msg: str) -> None:
        self.btn_soc_fetch.configure(state="normal", text="Buscar Informações")
        self.soc_status_lbl.configure(text=f"Erro ao consultar: {msg}")
        messagebox.showerror("Erro ao consultar mídia", msg)

    def _on_start_social_download(self) -> None:
        if self.soc_running:
            return
        url = self.soc_url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole um link da Twitch, Kick, TikTok ou Instagram.")
            return
        self._update_social_platform_badge()

        mode = self.soc_modes.get(self.soc_mode_var.get(), "best_mp4")
        self.soc_running = True
        self.soc_is_live_active = bool(
            self.current_social_info
            and self.current_social_info.url == url
            and self.current_social_info.is_live
        )
        self.soc_cancel_event.clear()
        self.btn_soc_download.configure(state="disabled")
        self.btn_soc_fetch.configure(state="disabled")

        if self.soc_is_live_active:
            self.btn_soc_cancel.configure(
                state="normal",
                text="Parar e Salvar Live",
                width=165,
                fg_color="#d97706",
                hover_color="#b45309",
            )
        else:
            self.btn_soc_cancel.configure(
                state="normal",
                text="Cancelar",
                width=110,
                fg_color="#a12b2b",
                hover_color="#c0392b",
            )

        self.soc_progress.set(0)
        self.soc_status_lbl.configure(
            text="Conectando à live..." if self.soc_is_live_active else "Preparando download..."
        )

        def _on_progress(percent: float, status_text: str) -> None:
            self.after(0, lambda: self._update_soc_progress(percent, status_text))

        def _worker() -> None:
            result = download_social_media(
                url,
                mode=mode,
                progress_callback=_on_progress,
                cancel_event=self.soc_cancel_event,
            )
            self.after(0, lambda: self._on_social_finished(result))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_soc_progress(self, percent: float, text: str) -> None:
        if text.startswith("AO VIVO") and not self.soc_is_live_active:
            self.soc_is_live_active = True
            self.btn_soc_cancel.configure(
                text="Parar e Salvar Live",
                width=165,
                fg_color="#d97706",
                hover_color="#b45309",
            )
        self.soc_progress.set(max(0.0, min(1.0, percent / 100.0)))
        self.soc_status_lbl.configure(text=text)

    def _on_cancel_social(self) -> None:
        if self.soc_running:
            self.soc_cancel_event.set()
            if self.soc_is_live_active:
                self.soc_status_lbl.configure(text="Finalizando e salvando a live...")
            else:
                self.soc_status_lbl.configure(text="Cancelando download...")

    def _on_social_finished(self, result: SocialDownloadResult) -> None:
        self.soc_running = False
        self.soc_is_live_active = False
        self.btn_soc_download.configure(state="normal")
        self.btn_soc_fetch.configure(state="normal")
        self.btn_soc_cancel.configure(
            state="disabled",
            text="Cancelar",
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
        )

        if result.success:
            self.soc_progress.set(1.0)
            dest = result.output_dir or self.downloads_dir
            self.soc_status_lbl.configure(text=result.message)
            messagebox.showinfo(
                "Download concluído",
                f"{result.message}\n\nSalvo em: {dest}",
            )
        else:
            self.soc_progress.set(0)
            self.soc_status_lbl.configure(text=result.message)
            if "cancelado" not in result.message.lower():
                messagebox.showerror("Não foi possível concluir", result.message)

    # ------------------------------------------------------------------
    # ABA 3: Spotify (Músicas, Álbuns & Playlists sem limite de 100)
    # ------------------------------------------------------------------
    def _build_spotify_tab(self) -> None:
        tab = self.tab_sp
        tab.grid_columnconfigure(0, weight=1)

        # Linha 0: Status da API Oficial + botão configurar
        api_bar = ctk.CTkFrame(tab, corner_radius=10)
        api_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        api_bar.grid_columnconfigure(0, weight=1)

        self.sp_api_status_lbl = ctk.CTkLabel(
            api_bar,
            text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            justify="left",
        )
        self.sp_api_status_lbl.grid(row=0, column=0, sticky="w", padx=12, pady=8)

        self.btn_sp_connect = ctk.CTkButton(
            api_bar,
            text="Conectar conta Spotify",
            height=30,
            width=175,
            fg_color="#1db954",
            hover_color="#1ed760",
            text_color="#0b1410",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_connect_spotify_account,
        )
        self.btn_sp_connect.grid(row=0, column=1, padx=(6, 6), pady=8)

        ctk.CTkButton(
            api_bar,
            text="Chaves API",
            height=30,
            width=95,
            fg_color="#3b4252",
            hover_color="#4c566a",
            font=ctk.CTkFont(size=12),
            command=self._open_spotify_creds_dialog,
        ).grid(row=0, column=2, padx=(0, 12), pady=8)

        self._refresh_spotify_api_badge()

        # Linha 1: Campo de link + botões
        url_frame = ctk.CTkFrame(tab, fg_color="transparent")
        url_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 6))
        url_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            url_frame,
            text="Link de música, álbum ou playlist do Spotify (ou importe um arquivo CSV):",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))

        self.sp_url_entry = ctk.CTkEntry(
            url_frame,
            placeholder_text="Cole aqui (ex: https://open.spotify.com/playlist/...)",
            height=38,
        )
        self.sp_url_entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))

        ctk.CTkButton(
            url_frame,
            text="Colar",
            width=72,
            height=38,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=self._paste_spotify_url,
        ).grid(row=1, column=1, padx=(0, 8))

        self.btn_sp_fetch = ctk.CTkButton(
            url_frame,
            text="Buscar Playlist / Música",
            width=165,
            height=38,
            command=self._on_fetch_spotify,
        )
        self.btn_sp_fetch.grid(row=1, column=2, padx=(0, 8))

        ctk.CTkButton(
            url_frame,
            text="Importar CSV",
            width=110,
            height=38,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=self._on_import_spotify_csv,
        ).grid(row=1, column=3)

        # Linha 2: Cartão de informações
        info_card = ctk.CTkFrame(tab, corner_radius=10)
        info_card.grid(row=2, column=0, sticky="ew", padx=12, pady=8)
        info_card.grid_columnconfigure(1, weight=1)

        self.sp_thumb_label = ctk.CTkLabel(
            info_card,
            text="Sem capa",
            width=128,
            height=128,
            fg_color="#1b1e24",
            corner_radius=8,
            text_color="#888f9a",
        )
        self.sp_thumb_label.grid(row=0, column=0, rowspan=3, padx=12, pady=12)

        self.sp_title_lbl = ctk.CTkLabel(
            info_card,
            text="Cole um link do Spotify e clique em 'Buscar Playlist / Música'.",
            font=ctk.CTkFont(size=15, weight="bold"),
            justify="left",
            wraplength=620,
        )
        self.sp_title_lbl.grid(row=0, column=1, sticky="nw", padx=(4, 12), pady=(14, 4))

        self.sp_meta_lbl = ctk.CTkLabel(
            info_card,
            text="Total de músicas: --  •  Origem: --",
            font=ctk.CTkFont(size=12),
            text_color="#a3acb9",
            justify="left",
        )
        self.sp_meta_lbl.grid(row=1, column=1, sticky="nw", padx=(4, 12), pady=2)

        self.sp_warn_lbl = ctk.CTkLabel(
            info_card,
            text="Dica: com a API Oficial gratuita configurada, playlists de 200, 500 ou 1000+ músicas são carregadas por completo.",
            font=ctk.CTkFont(size=12),
            text_color="#88c0d0",
            justify="left",
            wraplength=620,
        )
        self.sp_warn_lbl.grid(row=2, column=1, sticky="nw", padx=(4, 12), pady=(2, 12))

        # Linha 3: Opções de formato de áudio
        opts_frame = ctk.CTkFrame(tab, corner_radius=10)
        opts_frame.grid(row=3, column=0, sticky="ew", padx=12, pady=6)
        opts_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opts_frame,
            text="Formato do áudio:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=12)

        fmt_names = list(self.sp_formats.keys())
        self.sp_format_var = ctk.StringVar(value=fmt_names[0])
        ctk.CTkOptionMenu(
            opts_frame,
            variable=self.sp_format_var,
            values=fmt_names,
            height=34,
        ).grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=12)

        self.var_sp_skip_existing = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts_frame,
            text="Pular músicas já baixadas (permite retomar playlists grandes de onde parou)",
            variable=self.var_sp_skip_existing,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 12))

        # Linha 4: Barra de progresso e status
        prog_frame = ctk.CTkFrame(tab, fg_color="transparent")
        prog_frame.grid(row=4, column=0, sticky="ew", padx=12, pady=(8, 6))
        prog_frame.grid_columnconfigure(0, weight=1)

        self.sp_progress = ctk.CTkProgressBar(prog_frame, height=16)
        self.sp_progress.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.sp_progress.set(0)

        self.sp_status_lbl = ctk.CTkLabel(
            prog_frame,
            text="Pronto. As músicas do Spotify serão salvas em downloads/Spotify/ com capa e metadados.",
            font=ctk.CTkFont(size=12),
            text_color="#c0c6d0",
        )
        self.sp_status_lbl.grid(row=1, column=0, sticky="w")

        # Linha 5: Botões de ação
        actions = ctk.CTkFrame(tab, fg_color="transparent")
        actions.grid(row=5, column=0, sticky="ew", padx=12, pady=(8, 12))

        self.btn_sp_download = ctk.CTkButton(
            actions,
            text="Baixar Músicas",
            height=42,
            width=180,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#1db954",
            hover_color="#1ed760",
            text_color="#0b1410",
            command=self._on_start_spotify_download,
        )
        self.btn_sp_download.pack(side="left", padx=(0, 10))

        self.btn_sp_cancel = ctk.CTkButton(
            actions,
            text="Cancelar",
            height=42,
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
            state="disabled",
            command=self._on_cancel_spotify,
        )
        self.btn_sp_cancel.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            actions,
            text="Abrir pasta downloads/Spotify/",
            height=42,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=lambda: open_folder(self.spotify_dir),
        ).pack(side="right")

    def _refresh_spotify_api_badge(self) -> None:
        if has_spotify_user_auth():
            self.sp_api_status_lbl.configure(
                text="Conta Spotify conectada — playlists completas sem limite de 100 músicas (públicas e privadas).",
                text_color="#4ade80",
            )
            self.btn_sp_connect.configure(text="Reconectar Spotify", fg_color="#2d4f3c", text_color="#e5e7eb")
        elif has_spotify_credentials():
            self.sp_api_status_lbl.configure(
                text="Chaves salvas! Clique em 'Conectar conta Spotify' ao lado (1 vez) para liberar playlists com +100 músicas.",
                text_color="#fbbf24",
            )
            self.btn_sp_connect.configure(text="Conectar conta Spotify", fg_color="#1db954", text_color="#0b1410")
        else:
            self.sp_api_status_lbl.configure(
                text="Modo Preview ativo (até 100 músicas). Configure as Chaves API e conecte sua conta para baixar playlists inteiras.",
                text_color="#fbbf24",
            )
            self.btn_sp_connect.configure(text="Conectar conta Spotify", fg_color="#1db954", text_color="#0b1410")

    def _on_connect_spotify_account(self) -> None:
        if not has_spotify_credentials():
            self._open_spotify_creds_dialog()
            return

        self.btn_sp_connect.configure(state="disabled", text="Aguardando navegador...")
        self.sp_status_lbl.configure(
            text="Abrimos o login oficial do Spotify no navegador. Clique em 'Concordar' para conectar."
        )

        def _worker() -> None:
            try:
                authorize_spotify_user(timeout_seconds=120)
                self.after(0, self._on_spotify_connect_success)
            except Exception as exc:
                msg = str(exc)
                self.after(0, lambda: self._on_spotify_connect_error(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_spotify_connect_success(self) -> None:
        self.btn_sp_connect.configure(state="normal")
        self._refresh_spotify_api_badge()
        self.sp_status_lbl.configure(
            text="Conta Spotify conectada! Agora você pode baixar suas playlists completas sem limite de 100 músicas."
        )
        messagebox.showinfo(
            "Conectado com sucesso",
            "Sua conta Spotify foi conectada localmente!\n"
            "Agora playlists de qualquer tamanho (200, 500, 1000+ músicas) serão carregadas por completo.",
        )

    def _on_spotify_connect_error(self, msg: str) -> None:
        self.btn_sp_connect.configure(state="normal")
        self._refresh_spotify_api_badge()
        self.sp_status_lbl.configure(text=f"Não foi possível conectar: {msg}")
        messagebox.showerror("Erro ao conectar conta Spotify", msg)

    def _open_spotify_creds_dialog(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Configurar API Oficial do Spotify (Gratuita)")
        dialog.geometry("540x400")
        dialog.transient(self)
        dialog.grab_set()

        cid_atual, csec_atual = load_spotify_credentials()

        guide = (
            "Para baixar playlists com MAIS de 100 músicas sem limitação, crie uma chave gratuita oficial:\n\n"
            "1. Acesse developer.spotify.com/dashboard e entre com sua conta Spotify.\n"
            "2. Clique em 'Create app', dê qualquer nome (ex: MeuDownloader), marque 'Web API'\n"
            "   e coloque http://127.0.0.1:8888/callback em Redirect URI.\n"
            "3. Abra Settings, copie o Client ID e o Client Secret e cole abaixo.\n"
            "   (Suas chaves ficam salvas apenas neste computador.)"
        )
        ctk.CTkLabel(
            dialog,
            text=guide,
            justify="left",
            wraplength=500,
            font=ctk.CTkFont(size=12),
        ).pack(padx=20, pady=(16, 10), anchor="w")

        ctk.CTkButton(
            dialog,
            text="Abrir Painel Oficial do Spotify no Navegador",
            fg_color="#3b4252",
            hover_color="#4c566a",
            height=32,
            command=lambda: webbrowser.open("https://developer.spotify.com/dashboard"),
        ).pack(padx=20, pady=(0, 12), anchor="w")

        ctk.CTkLabel(dialog, text="Client ID:", font=ctk.CTkFont(weight="bold")).pack(
            padx=20, anchor="w"
        )
        entry_id = ctk.CTkEntry(dialog, width=490, height=34)
        entry_id.pack(padx=20, pady=(4, 10))
        entry_id.insert(0, cid_atual)

        ctk.CTkLabel(dialog, text="Client Secret:", font=ctk.CTkFont(weight="bold")).pack(
            padx=20, anchor="w"
        )
        entry_sec = ctk.CTkEntry(dialog, width=490, height=34, show="*")
        entry_sec.pack(padx=20, pady=(4, 16))
        entry_sec.insert(0, csec_atual)

        def _save() -> None:
            save_spotify_credentials(entry_id.get(), entry_sec.get())
            self._refresh_spotify_api_badge()
            dialog.destroy()
            messagebox.showinfo(
                "Salvo com sucesso",
                "Credenciais da API Oficial do Spotify salvas localmente!\n"
                "Agora você pode buscar e baixar playlists de qualquer tamanho.",
            )

        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(0, 14))

        ctk.CTkButton(
            btn_row,
            text="Salvar Credenciais",
            fg_color="#1db954",
            hover_color="#1ed760",
            text_color="#0b1410",
            font=ctk.CTkFont(weight="bold"),
            command=_save,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="Fechar",
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=dialog.destroy,
        ).pack(side="right")

    def _paste_spotify_url(self) -> None:
        try:
            text = self.clipboard_get().strip()
            if text:
                self.sp_url_entry.delete(0, "end")
                self.sp_url_entry.insert(0, text)
        except Exception:
            pass

    def _on_fetch_spotify(self) -> None:
        url = self.sp_url_entry.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole um link do Spotify antes de buscar.")
            return

        self.btn_sp_fetch.configure(state="disabled", text="Buscando...")
        self.sp_status_lbl.configure(text="Consultando Spotify (carregando todas as faixas)...")

        def _status(msg: str) -> None:
            self.after(0, lambda: self.sp_status_lbl.configure(text=msg))

        def _worker() -> None:
            try:
                info = fetch_spotify_info(url, status_callback=_status)
                pil_img = None
                if info.cover_url:
                    try:
                        with urllib.request.urlopen(info.cover_url, timeout=10) as resp:
                            raw = resp.read()
                        pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
                        pil_img.thumbnail((128, 128))
                    except Exception:
                        pil_img = None
                self.after(0, lambda: self._apply_spotify_info(info, pil_img))
            except Exception as exc:
                msg = str(exc)
                self.after(0, lambda: self._on_spotify_fetch_error(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_import_spotify_csv(self) -> None:
        path = filedialog.askopenfilename(
            title="Selecione um arquivo CSV de playlist do Spotify (ex: Exportify)",
            filetypes=[("Arquivos CSV", "*.csv"), ("Todos os arquivos", "*.*")],
        )
        if not path:
            return
        try:
            info = load_tracks_from_csv(Path(path))
            self._apply_spotify_info(info, None)
        except Exception as exc:
            messagebox.showerror("Erro ao importar CSV", str(exc))

    def _apply_spotify_info(
        self, info: SpotifyCollectionInfo, pil_img: Image.Image | None
    ) -> None:
        self.current_spotify_info = info
        self.btn_sp_fetch.configure(state="normal", text="Buscar Playlist / Música")

        self.sp_title_lbl.configure(text=info.name)
        mode_labels = {
            "official_api": "API Oficial (completa)",
            "preview": "Preview pública",
            "csv": "Arquivo CSV",
        }
        mode_txt = mode_labels.get(info.source_mode, info.source_mode)
        owner_part = f"  •  Por: {info.owner}" if info.owner else ""
        self.sp_meta_lbl.configure(
            text=f"Total carregado: {len(info.tracks)} música(s){owner_part}  •  Modo: {mode_txt}"
        )

        if info.truncated_at_100:
            self.sp_warn_lbl.configure(
                text=(
                    "ATENÇÃO: esta playlist atingiu o limite de 100 músicas da preview do link. "
                    "Clique em 'Configurar API Spotify (grátis)' acima (ou importe um CSV) "
                    "para carregar e baixar TODAS as músicas!"
                ),
                text_color="#fbbf24",
            )
        else:
            self.sp_warn_lbl.configure(
                text=f"Pronto! {len(info.tracks)} música(s) pronta(s) para download com capa e metadados.",
                text_color="#4ade80",
            )

        if pil_img is not None:
            self.sp_thumb_ctk_image = ctk.CTkImage(
                light_image=pil_img, dark_image=pil_img, size=pil_img.size
            )
            self.sp_thumb_label.configure(image=self.sp_thumb_ctk_image, text="")
        else:
            self.sp_thumb_label.configure(image=None, text="Spotify")

        self.sp_status_lbl.configure(
            text=f"{len(info.tracks)} música(s) carregada(s). Escolha o formato e clique em Baixar Músicas."
        )

    def _on_spotify_fetch_error(self, msg: str) -> None:
        self.btn_sp_fetch.configure(state="normal", text="Buscar Playlist / Música")
        self.sp_status_lbl.configure(text=f"Erro ao consultar Spotify: {msg}")
        messagebox.showerror("Erro ao consultar Spotify", msg)

    def _on_start_spotify_download(self) -> None:
        if self.sp_running:
            return

        url = self.sp_url_entry.get().strip()
        if self.current_spotify_info is None and not url:
            messagebox.showwarning(
                "Aviso", "Cole um link do Spotify (ou importe um CSV) antes de baixar."
            )
            return

        codec, quality = self.sp_formats.get(self.sp_format_var.get(), ("mp3", "320"))
        skip_existing = self.var_sp_skip_existing.get()

        self.sp_running = True
        self.sp_cancel_event.clear()
        self.btn_sp_download.configure(state="disabled")
        self.btn_sp_fetch.configure(state="disabled")
        self.btn_sp_cancel.configure(state="normal")
        self.sp_progress.set(0)
        self.sp_status_lbl.configure(text="Preparando download das músicas do Spotify...")

        def _on_progress(percent: float, status_text: str) -> None:
            self.after(0, lambda: self._update_sp_progress(percent, status_text))

        def _worker() -> None:
            try:
                info = self.current_spotify_info
                if info is None or (info.source_mode != "csv" and url and info.url != url):
                    info = fetch_spotify_info(
                        url,
                        status_callback=lambda m: self.after(
                            0, lambda: self.sp_status_lbl.configure(text=m)
                        ),
                    )
                    self.current_spotify_info = info

                result = download_spotify_collection(
                    info,
                    self.spotify_dir,
                    audio_codec=codec,
                    audio_quality=quality,
                    skip_existing=skip_existing,
                    progress_callback=_on_progress,
                    cancel_event=self.sp_cancel_event,
                )
            except Exception as exc:
                result = SpotifyDownloadResult(success=False, message=f"Erro: {exc}")

            self.after(0, lambda: self._on_spotify_finished(result))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_sp_progress(self, percent: float, text: str) -> None:
        self.sp_progress.set(max(0.0, min(1.0, percent / 100.0)))
        self.sp_status_lbl.configure(text=text)

    def _on_cancel_spotify(self) -> None:
        if self.sp_running:
            self.sp_cancel_event.set()
            self.sp_status_lbl.configure(text="Cancelando download do Spotify...")

    def _on_spotify_finished(self, result: SpotifyDownloadResult) -> None:
        self.sp_running = False
        self.btn_sp_download.configure(state="normal")
        self.btn_sp_fetch.configure(state="normal")
        self.btn_sp_cancel.configure(state="disabled")

        if result.success:
            self.sp_progress.set(1.0)
            self.sp_status_lbl.configure(text=result.message)
            dest = result.output_dir or self.spotify_dir
            messagebox.showinfo(
                "Download do Spotify concluído",
                f"{result.message}\n\nSalvo em: {dest}",
            )
        else:
            self.sp_progress.set(0)
            self.sp_status_lbl.configure(text=result.message)
            if "cancelado" not in result.message.lower():
                messagebox.showerror("Erro no download do Spotify", result.message)

    # ------------------------------------------------------------------
    # ABA 3: Conversor Universal
    # ------------------------------------------------------------------
    def _build_converter_tab(self) -> None:
        tab = self.tab_conv
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        # Linha 0: Botões de seleção de arquivos
        top_btns = ctk.CTkFrame(tab, fg_color="transparent")
        top_btns.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))

        ctk.CTkButton(
            top_btns,
            text="Escolher Arquivo(s)...",
            height=36,
            command=self._choose_files,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            top_btns,
            text="Carregar da pasta entrada/",
            height=36,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=lambda: self._load_entrada_files(silent=False),
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            top_btns,
            text="Limpar Lista",
            height=36,
            width=105,
            fg_color="#4c3338",
            hover_color="#6b444c",
            command=self._clear_files,
        ).pack(side="left")

        ctk.CTkButton(
            top_btns,
            text="Abrir pasta entrada/",
            height=36,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=lambda: open_folder(self.entrada_dir),
        ).pack(side="right")

        # Linha 1: Lista de arquivos selecionados
        list_frame = ctk.CTkFrame(tab, corner_radius=10)
        list_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=6)
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(1, weight=1)

        self.conv_list_header = ctk.CTkLabel(
            list_frame,
            text="Arquivos na fila de conversão (seus arquivos originais nunca são alterados):",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.conv_list_header.grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))

        self.files_textbox = ctk.CTkTextbox(list_frame, height=150, font=ctk.CTkFont(size=12))
        self.files_textbox.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.files_textbox.configure(state="disabled")

        # Linha 2: Formato de destino e modo de conversão
        opts_frame = ctk.CTkFrame(tab, corner_radius=10)
        opts_frame.grid(row=2, column=0, sticky="ew", padx=12, pady=8)
        opts_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opts_frame,
            text="Formato de destino:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=12)

        conv_names = [p["nome"] for p in self.convert_profiles]
        self.conv_format_var = ctk.StringVar(value=conv_names[0] if conv_names else "")
        self.conv_format_menu = ctk.CTkOptionMenu(
            opts_frame,
            variable=self.conv_format_var,
            values=conv_names,
            height=34,
        )
        self.conv_format_menu.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=12)

        self.conv_mode_var = ctk.StringVar(value="fast")
        ctk.CTkRadioButton(
            opts_frame,
            text="Conversão Rápida (Copiar fluxo sem re-encodar quando possível)",
            variable=self.conv_mode_var,
            value="fast",
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 6))

        ctk.CTkRadioButton(
            opts_frame,
            text="Re-encodar para compatibilidade máxima (funciona em qualquer TV, celular e player)",
            variable=self.conv_mode_var,
            value="compat",
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 8))

        self.var_use_gpu = ctk.BooleanVar(value=self.nvenc_available)
        ctk.CTkCheckBox(
            opts_frame,
            text="Usar placa de vídeo (NVIDIA NVENC) para acelerar re-encodes",
            variable=self.var_use_gpu,
            state="normal" if self.nvenc_available else "disabled",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 12))

        # Linha 3: Barra de progresso e status
        prog_frame = ctk.CTkFrame(tab, fg_color="transparent")
        prog_frame.grid(row=3, column=0, sticky="ew", padx=12, pady=(8, 6))
        prog_frame.grid_columnconfigure(0, weight=1)

        self.conv_progress = ctk.CTkProgressBar(prog_frame, height=16)
        self.conv_progress.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.conv_progress.set(0)

        self.conv_status_lbl = ctk.CTkLabel(
            prog_frame,
            text="Pronto. Os arquivos convertidos serão salvos na pasta convertidos/.",
            font=ctk.CTkFont(size=12),
            text_color="#c0c6d0",
        )
        self.conv_status_lbl.grid(row=1, column=0, sticky="w")

        # Linha 4: Botões de ação
        actions = ctk.CTkFrame(tab, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=12, pady=(8, 12))

        self.btn_convert = ctk.CTkButton(
            actions,
            text="Converter Agora",
            height=42,
            width=180,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#238636",
            hover_color="#2ea043",
            command=self._on_start_convert,
        )
        self.btn_convert.pack(side="left", padx=(0, 10))

        self.btn_conv_cancel = ctk.CTkButton(
            actions,
            text="Cancelar",
            height=42,
            width=110,
            fg_color="#a12b2b",
            hover_color="#c0392b",
            state="disabled",
            command=self._on_cancel_convert,
        )
        self.btn_conv_cancel.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            actions,
            text="Abrir pasta convertidos/",
            height=42,
            fg_color="#3b4252",
            hover_color="#4c566a",
            command=lambda: open_folder(self.convertidos_dir),
        ).pack(side="right")

    def _choose_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Escolha os arquivos de áudio ou vídeo para converter",
            initialdir=str(self.entrada_dir),
        )
        if not paths:
            return
        for raw in paths:
            p = Path(raw)
            if p not in self.selected_files:
                self.selected_files.append(p)
        self._render_selected_files()

    def _load_entrada_files(self, silent: bool = False) -> None:
        found = list_input_media_files(self.entrada_dir)
        if not found:
            if not silent:
                messagebox.showinfo(
                    "Pasta entrada/ vazia",
                    f"Nenhum arquivo de áudio ou vídeo encontrado em:\n{self.entrada_dir}\n\n"
                    "Coloque seus arquivos nessa pasta ou clique em 'Escolher Arquivo(s)...'.",
                )
            self._render_selected_files()
            return

        for p in found:
            if p not in self.selected_files:
                self.selected_files.append(p)
        self._render_selected_files()

    def _clear_files(self) -> None:
        self.selected_files.clear()
        self._render_selected_files()

    def _render_selected_files(self) -> None:
        self.files_textbox.configure(state="normal")
        self.files_textbox.delete("1.0", "end")
        if not self.selected_files:
            self.files_textbox.insert(
                "end",
                "Nenhum arquivo selecionado.\n"
                "Coloque arquivos na pasta entrada/ e clique em 'Carregar da pasta entrada/',\n"
                "ou clique em 'Escolher Arquivo(s)...'.",
            )
        else:
            for idx, p in enumerate(self.selected_files, start=1):
                size_str = format_bytes(p.stat().st_size) if p.exists() else "?"
                self.files_textbox.insert("end", f"{idx}. {p.name}  ({size_str})\n")
        self.files_textbox.configure(state="disabled")

    def _on_start_convert(self) -> None:
        if self.conv_running:
            return
        if not self.selected_files:
            # Tenta carregar automaticamente da pasta entrada/ antes de avisar
            self._load_entrada_files(silent=True)
            if not self.selected_files:
                messagebox.showwarning(
                    "Nenhum arquivo",
                    "Escolha pelo menos um arquivo ou coloque arquivos na pasta entrada/.",
                )
                return

        profile = self.conv_profile_map.get(self.conv_format_var.get())
        if not profile:
            return

        fast_copy = self.conv_mode_var.get() == "fast"
        use_gpu = self.var_use_gpu.get()
        files_to_process = list(self.selected_files)

        self.conv_running = True
        self.conv_cancel_event.clear()
        self.btn_convert.configure(state="disabled")
        self.btn_conv_cancel.configure(state="normal")
        self.conv_progress.set(0)

        def _worker() -> None:
            total = len(files_to_process)
            ok_count = 0
            errors: list[str] = []

            for i, fpath in enumerate(files_to_process, start=1):
                if self.conv_cancel_event.is_set():
                    break

                prefix = f"[{i}/{total}] {fpath.name}"

                def _cb(percent: float, detail: str, pfx: str = prefix) -> None:
                    self.after(0, lambda: self._update_conv_progress(percent, f"{pfx} — {detail}"))

                self.after(0, lambda pfx=prefix: self._update_conv_progress(0, f"{pfx} — analisando duração..."))
                res: ConversionResult = convert_file(
                    fpath,
                    self.convertidos_dir,
                    profile,
                    fast_copy=fast_copy,
                    use_gpu=use_gpu,
                    progress_callback=_cb,
                    cancel_event=self.conv_cancel_event,
                )
                if res.success:
                    ok_count += 1
                else:
                    if "cancelada" in res.message.lower():
                        break
                    errors.append(res.message)

            self.after(0, lambda: self._on_convert_finished(ok_count, total, errors))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_conv_progress(self, percent: float, text: str) -> None:
        self.conv_progress.set(max(0.0, min(1.0, percent / 100.0)))
        self.conv_status_lbl.configure(text=text)

    def _on_cancel_convert(self) -> None:
        if self.conv_running:
            self.conv_cancel_event.set()
            self.conv_status_lbl.configure(text="Cancelando conversão...")

    def _on_convert_finished(self, ok_count: int, total: int, errors: list[str]) -> None:
        self.conv_running = False
        self.btn_convert.configure(state="normal")
        self.btn_conv_cancel.configure(state="disabled")

        if self.conv_cancel_event.is_set():
            self.conv_progress.set(0)
            self.conv_status_lbl.configure(text="Conversão cancelada pelo usuário.")
            return

        if errors:
            self.conv_status_lbl.configure(
                text=f"Finalizado com avisos: {ok_count}/{total} convertido(s)."
            )
            messagebox.showwarning(
                "Conversão finalizada com erros",
                f"Convertidos: {ok_count}/{total}\n\nErros:\n" + "\n".join(errors[:5]),
            )
        else:
            self.conv_progress.set(1.0)
            self.conv_status_lbl.configure(
                text=f"Tudo pronto! {ok_count}/{total} arquivo(s) salvo(s) em convertidos/."
            )
            messagebox.showinfo(
                "Conversão concluída",
                f"{ok_count} arquivo(s) convertido(s) com sucesso!\n\n"
                f"Salvos em: {self.convertidos_dir}\n"
                "(Seus arquivos originais permanecem intactos.)",
            )


def run_app() -> None:
    app = MediaStudioApp()
    app.mainloop()
