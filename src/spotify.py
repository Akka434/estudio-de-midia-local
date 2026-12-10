"""Motor de consulta e download de músicas, álbuns e playlists do Spotify.

- Para playlists com mais de 100 músicas: usa a API oficial do Spotify com
  paginação automática (lotes de 100 seguindo o campo 'next') e tratamento
  de rate-limit (HTTP 429).
- Para uso rápido sem credenciais: lê metadados públicos (música única, álbuns
  e playlists até 100 itens) ou importa arquivos CSV (ex: Exportify) de qualquer
  tamanho.
- O áudio é baixado via yt-dlp (YouTube/YouTube Music) escolhendo o resultado
  mais fiel à duração oficial, e gravado com capa e metadados do Spotify via
  mutagen + FFmpeg.
"""

from __future__ import annotations

import base64
import csv
import http.server
import json
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests
import yt_dlp
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TRCK, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover

from .utils import (
    PROJECT_ROOT,
    ensure_binaries_in_path,
    load_profiles,
    setup_logger,
)

logger = setup_logger("spotify")

SPOTIFY_CREDS_PATH = PROJECT_ROOT / "spotify_credenciais.json"
SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8888/callback"
SPOTIFY_OAUTH_SCOPES = "playlist-read-private playlist-read-collaborative user-library-read"

SPOTIFY_URL_RE = re.compile(
    r"open\.spotify\.com/(?:intl-[a-z]{2}/)?(track|playlist|album)/([A-Za-z0-9]+)"
)
SPOTIFY_URI_RE = re.compile(r"spotify:(track|playlist|album):([A-Za-z0-9]+)")

INVALID_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class SpotifyCancelledError(Exception):
    """Lançada quando o usuário cancela um download do Spotify."""


@dataclass
class SpotifyTrack:
    title: str
    artists: list[str]
    album: str = ""
    duration_ms: int | None = None
    cover_url: str | None = None
    track_number: int | None = None
    release_year: str = ""
    spotify_id: str = ""

    @property
    def artist_str(self) -> str:
        return ", ".join(self.artists) if self.artists else "Artista Desconhecido"

    @property
    def search_query(self) -> str:
        primary_artist = self.artists[0] if self.artists else ""
        return f"{primary_artist} - {self.title}".strip(" -")


@dataclass
class SpotifyCollectionInfo:
    url: str
    kind: str  # "track", "playlist", "album", "csv"
    name: str
    owner: str = ""
    cover_url: str | None = None
    tracks: list[SpotifyTrack] = field(default_factory=list)
    total_reported: int | None = None
    truncated_at_100: bool = False
    source_mode: str = "preview"  # "official_api", "preview", "csv"


@dataclass
class SpotifyDownloadResult:
    success: bool
    downloaded: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    output_dir: Path | None = None
    message: str = ""


ProgressCallback = Callable[[float, str], None]


# ------------------------------------------------------------------
# Credenciais locais da API Oficial do Spotify + OAuth2 (conta pessoal)
# ------------------------------------------------------------------
def _load_creds_dict() -> dict[str, Any]:
    if not SPOTIFY_CREDS_PATH.is_file():
        return {}
    try:
        return json.loads(SPOTIFY_CREDS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_creds_dict(data: dict[str, Any]) -> None:
    SPOTIFY_CREDS_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_spotify_credentials() -> tuple[str, str]:
    """Lê Client ID e Client Secret salvos localmente em spotify_credenciais.json."""
    data = _load_creds_dict()
    return str(data.get("client_id", "")).strip(), str(data.get("client_secret", "")).strip()


def save_spotify_credentials(client_id: str, client_secret: str) -> None:
    """Salva Client ID e Client Secret localmente (preservando tokens se já existirem)."""
    data = _load_creds_dict()
    old_id = str(data.get("client_id", "")).strip()
    new_id = client_id.strip()
    data["client_id"] = new_id
    data["client_secret"] = client_secret.strip()
    if old_id != new_id:
        data.pop("access_token", None)
        data.pop("refresh_token", None)
        data.pop("expires_at", None)
    _save_creds_dict(data)


def has_spotify_credentials() -> bool:
    cid, csec = load_spotify_credentials()
    return bool(cid and csec)


def has_spotify_user_auth() -> bool:
    """Retorna True se o usuário já conectou sua conta Spotify via OAuth2."""
    data = _load_creds_dict()
    return bool(data.get("client_id") and data.get("client_secret") and data.get("refresh_token"))


def authorize_spotify_user(timeout_seconds: int = 120) -> None:
    """Abre o login oficial do Spotify no navegador e captura o código em 127.0.0.1:8888/callback."""
    cid, csec = load_spotify_credentials()
    if not cid or not csec:
        raise RuntimeError("Salve primeiro o Client ID e o Client Secret da API do Spotify.")

    state_expected = secrets.token_urlsafe(16)
    result_box: dict[str, str | None] = {"code": None, "error": None}
    done_event = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [None])[0]
            state_got = (qs.get("state") or [None])[0]
            code = (qs.get("code") or [None])[0]

            if err:
                result_box["error"] = f"Autorização recusada pelo Spotify: {err}"
                body = "<h2>Autorização cancelada.</h2><p>Você já pode fechar esta aba.</p>"
            elif state_got != state_expected or not code:
                result_box["error"] = "Resposta de autenticação inválida."
                body = "<h2>Erro de autenticação.</h2><p>Feche esta aba e tente novamente.</p>"
            else:
                result_box["code"] = code
                body = (
                    "<h2 style='font-family:sans-serif;color:#1db954;'>"
                    "Conta Spotify conectada com sucesso!</h2>"
                    "<p style='font-family:sans-serif;'>Você já pode fechar esta aba e voltar para o Estúdio de Mídia.</p>"
                )

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            done_event.set()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 8888), _CallbackHandler)
    server.timeout = 1.0

    auth_params = urllib.parse.urlencode(
        {
            "client_id": cid,
            "response_type": "code",
            "redirect_uri": SPOTIFY_REDIRECT_URI,
            "scope": SPOTIFY_OAUTH_SCOPES,
            "state": state_expected,
        }
    )
    auth_url = f"https://accounts.spotify.com/authorize?{auth_params}"
    webbrowser.open(auth_url)

    deadline = time.monotonic() + timeout_seconds
    try:
        while not done_event.is_set() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()

    if result_box["error"]:
        raise RuntimeError(result_box["error"])
    if not result_box["code"]:
        raise RuntimeError("Tempo esgotado aguardando a confirmação no navegador.")

    # Troca o código por access_token + refresh_token
    auth_b64 = base64.b64encode(f"{cid}:{csec}".encode("utf-8")).decode("ascii")
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={
            "Authorization": f"Basic {auth_b64}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "code": result_box["code"],
            "redirect_uri": SPOTIFY_REDIRECT_URI,
        },
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Erro ao obter token do Spotify (HTTP {resp.status_code}): {resp.text[:200]}")

    tok_data = resp.json()
    creds = _load_creds_dict()
    creds["access_token"] = tok_data.get("access_token", "")
    if tok_data.get("refresh_token"):
        creds["refresh_token"] = tok_data["refresh_token"]
    creds["expires_at"] = int(time.time()) + int(tok_data.get("expires_in", 3600)) - 60
    _save_creds_dict(creds)
    logger.info("Conta Spotify autenticada com sucesso via OAuth2.")


def _get_user_access_token() -> str | None:
    """Retorna um token OAuth2 de usuário válido (renovando automaticamente com refresh_token)."""
    data = _load_creds_dict()
    cid = str(data.get("client_id", "")).strip()
    csec = str(data.get("client_secret", "")).strip()
    refresh = str(data.get("refresh_token", "")).strip()
    if not (cid and csec and refresh):
        return None

    access = str(data.get("access_token", "")).strip()
    expires_at = int(data.get("expires_at") or 0)
    if access and time.time() < expires_at:
        return access

    auth_b64 = base64.b64encode(f"{cid}:{csec}".encode("utf-8")).decode("ascii")
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={
            "Authorization": f"Basic {auth_b64}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"grant_type": "refresh_token", "refresh_token": refresh},
        timeout=15,
    )
    if resp.status_code != 200:
        logger.warning("Falha ao renovar token OAuth2 do Spotify (HTTP %s).", resp.status_code)
        return None

    tok_data = resp.json()
    new_access = str(tok_data.get("access_token", "")).strip()
    if not new_access:
        return None
    data["access_token"] = new_access
    if tok_data.get("refresh_token"):
        data["refresh_token"] = tok_data["refresh_token"]
    data["expires_at"] = int(time.time()) + int(tok_data.get("expires_in", 3600)) - 60
    _save_creds_dict(data)
    return new_access


def _sanitize_filename(name: str, max_len: int = 120) -> str:
    clean = INVALID_WIN_CHARS_RE.sub("_", name).strip(" .")
    clean = re.sub(r"\s+", " ", clean)
    if not clean:
        clean = "sem_nome"
    return clean[:max_len].rstrip(" .")


def parse_spotify_url(url: str) -> tuple[str, str]:
    """Extrai (tipo, id) de um link ou URI do Spotify (suporta links curtos spotify.link)."""
    url = url.strip()
    if not url:
        raise ValueError("Informe um link válido do Spotify.")

    m = SPOTIFY_URI_RE.search(url)
    if m:
        return m.group(1), m.group(2)

    m = SPOTIFY_URL_RE.search(url)
    if m:
        return m.group(1), m.group(2)

    # Resolve redirecionamento de links curtos (spotify.link / spoti.fi)
    if "spotify.link" in url or "spoti.fi" in url:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            allow_redirects=True,
            timeout=15,
        )
        m = SPOTIFY_URL_RE.search(resp.url)
        if m:
            return m.group(1), m.group(2)

    raise ValueError(
        "Link do Spotify não reconhecido. Use um link de música (track), "
        "playlist ou álbum do Spotify."
    )


# ------------------------------------------------------------------
# Cliente da API Oficial do Spotify (Paginação completa > 100 músicas)
# ------------------------------------------------------------------
def _get_official_access_token(client_id: str, client_secret: str) -> str:
    auth_raw = f"{client_id}:{client_secret}".encode("utf-8")
    auth_b64 = base64.b64encode(auth_raw).decode("ascii")
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={
            "Authorization": f"Basic {auth_b64}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Credenciais da API do Spotify recusadas (HTTP {resp.status_code}). "
            "Verifique seu Client ID e Client Secret."
        )
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("A API do Spotify não retornou um token de acesso válido.")
    return str(token)


def _spotify_api_get(
    url: str,
    token: str,
    params: dict[str, Any] | None = None,
    max_retries: int = 5,
) -> dict[str, Any]:
    """GET na API oficial do Spotify com espera automática em caso de HTTP 429."""
    headers = {"Authorization": f"Bearer {token}"}
    for attempt in range(max_retries):
        resp = requests.get(url, headers=headers, params=params, timeout=20)
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "2"))
            wait_sec = min(max(retry_after, 1), 30)
            logger.warning("Spotify rate limit (429). Aguardando %ss...", wait_sec)
            time.sleep(wait_sec)
            continue
        if resp.status_code == 404:
            raise RuntimeError(
                "Item não encontrado no Spotify. Verifique se o link está correto "
                "e se a playlist é pública."
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"Erro na API do Spotify (HTTP {resp.status_code}): {resp.text[:200]}")
        return resp.json()
    raise RuntimeError("Muitas requisições ao Spotify (limite temporário). Tente novamente em instantes.")


def _parse_api_track(track_obj: dict[str, Any], fallback_cover: str | None = None) -> SpotifyTrack | None:
    if not track_obj or track_obj.get("is_local"):
        return None
    name = (track_obj.get("name") or "").strip()
    if not name:
        return None

    artists = [
        a.get("name", "").strip()
        for a in (track_obj.get("artists") or [])
        if a and a.get("name")
    ]
    album_obj = track_obj.get("album") or {}
    album_name = (album_obj.get("name") or "").strip()
    release_date = str(album_obj.get("release_date") or "")
    release_year = release_date[:4] if len(release_date) >= 4 else ""

    images = album_obj.get("images") or []
    cover_url = images[0].get("url") if images else fallback_cover

    return SpotifyTrack(
        title=name,
        artists=artists or ["Artista Desconhecido"],
        album=album_name,
        duration_ms=track_obj.get("duration_ms"),
        cover_url=cover_url,
        track_number=track_obj.get("track_number"),
        release_year=release_year,
        spotify_id=str(track_obj.get("id") or ""),
    )


def fetch_via_official_api(
    url: str,
    kind: str,
    item_id: str,
    client_id: str,
    client_secret: str,
    status_callback: Callable[[str], None] | None = None,
) -> SpotifyCollectionInfo:
    """Busca TODAS as músicas usando a API oficial do Spotify com paginação completa."""
    token = _get_official_access_token(client_id, client_secret)

    if kind == "track":
        data = _spotify_api_get(f"https://api.spotify.com/v1/tracks/{item_id}", token)
        track = _parse_api_track(data)
        if not track:
            raise RuntimeError("Não foi possível ler os dados dessa música.")
        return SpotifyCollectionInfo(
            url=url,
            kind="track",
            name=f"{track.artist_str} - {track.title}",
            owner=track.artist_str,
            cover_url=track.cover_url,
            tracks=[track],
            total_reported=1,
            truncated_at_100=False,
            source_mode="official_api",
        )

    if kind == "album":
        data = _spotify_api_get(f"https://api.spotify.com/v1/albums/{item_id}", token)
        album_name = data.get("name") or "Álbum Spotify"
        images = data.get("images") or []
        cover_url = images[0].get("url") if images else None
        release_year = str(data.get("release_date") or "")[:4]
        owner = ", ".join(a.get("name", "") for a in (data.get("artists") or []) if a.get("name"))

        tracks: list[SpotifyTrack] = []
        tracks_page = data.get("tracks") or {}
        total = tracks_page.get("total")
        next_url: str | None = None

        while True:
            for item in tracks_page.get("items") or []:
                if not item:
                    continue
                artists = [a.get("name", "").strip() for a in (item.get("artists") or []) if a.get("name")]
                tracks.append(
                    SpotifyTrack(
                        title=(item.get("name") or "").strip(),
                        artists=artists or [owner or "Artista Desconhecido"],
                        album=album_name,
                        duration_ms=item.get("duration_ms"),
                        cover_url=cover_url,
                        track_number=item.get("track_number"),
                        release_year=release_year,
                        spotify_id=str(item.get("id") or ""),
                    )
                )
            next_url = tracks_page.get("next")
            if not next_url:
                break
            if status_callback:
                status_callback(f"Carregando álbum completo ({len(tracks)}/{total or '?'})...")
            tracks_page = _spotify_api_get(next_url, token)

        return SpotifyCollectionInfo(
            url=url,
            kind="album",
            name=album_name,
            owner=owner,
            cover_url=cover_url,
            tracks=tracks,
            total_reported=total or len(tracks),
            truncated_at_100=False,
            source_mode="official_api",
        )

    # Playlist: na API 2026 do Spotify, /playlists/{id}/items exige autenticação de usuário (OAuth2)
    user_token = _get_user_access_token()
    active_token = user_token or token

    meta = _spotify_api_get(
        f"https://api.spotify.com/v1/playlists/{item_id}",
        active_token,
    )
    pl_name = meta.get("name") or "Playlist Spotify"
    owner = (meta.get("owner") or {}).get("display_name") or ""
    images = meta.get("images") or []
    cover_url = images[0].get("url") if images else None
    items_meta = meta.get("items") or meta.get("tracks") or {}
    total_reported = items_meta.get("total")

    tracks = []
    # Novo endpoint oficial (/items) com paginação completa de 100 em 100
    next_url: str | None = f"https://api.spotify.com/v1/playlists/{item_id}/items"
    params: dict[str, Any] | None = {
        "limit": 100,
        "offset": 0,
        "additional_types": "track",
    }

    while next_url:
        page = _spotify_api_get(next_url, active_token, params=params)
        params = None  # Nas próximas páginas, o próprio campo 'next' já traz offset e limit
        for idx, entry in enumerate(page.get("items") or [], start=len(tracks) + 1):
            if not entry:
                continue
            track_obj = entry.get("item") or entry.get("track")
            parsed = _parse_api_track(track_obj, fallback_cover=cover_url)
            if parsed:
                if not parsed.track_number:
                    parsed.track_number = idx
                tracks.append(parsed)

        if status_callback:
            status_callback(
                f"Carregando playlist completa via API oficial: {len(tracks)}/{total_reported or '?'} músicas..."
            )
        next_url = page.get("next")

    return SpotifyCollectionInfo(
        url=url,
        kind="playlist",
        name=pl_name,
        owner=owner,
        cover_url=cover_url,
        tracks=tracks,
        total_reported=total_reported or len(tracks),
        truncated_at_100=False,
        source_mode="official_api",
    )


# ------------------------------------------------------------------
# Modo Rápido (página pública do Spotify, sem credenciais — até 100 itens)
# ------------------------------------------------------------------
def fetch_via_public_preview(url: str, kind: str, item_id: str) -> SpotifyCollectionInfo:
    """Lê metadados públicos do Spotify sem precisar de chaves (playlists limitadas a 100 na preview)."""
    embed_url = f"https://open.spotify.com/embed/{kind}/{item_id}"
    resp = requests.get(
        embed_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Não foi possível acessar o link público do Spotify (HTTP {resp.status_code})."
        )

    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        resp.text,
        re.DOTALL,
    )
    if not m:
        raise RuntimeError("Não foi possível ler os dados públicos desse link do Spotify.")

    data = json.loads(m.group(1))
    entity = (
        data.get("props", {})
        .get("pageProps", {})
        .get("state", {})
        .get("data", {})
        .get("entity")
    )
    if not entity:
        raise RuntimeError("Link do Spotify inválido ou privado.")

    cover_sources = (entity.get("visualIdentity") or {}).get("image") or []
    cover_url = cover_sources[0].get("url") if cover_sources else None
    if not cover_url:
        cover_art = (entity.get("coverArt") or {}).get("sources") or []
        cover_url = cover_art[0].get("url") if cover_art else None

    if kind == "track":
        title = (entity.get("name") or entity.get("title") or "Música").strip()
        artists = [
            a.get("name", "").strip()
            for a in (entity.get("artists") or [])
            if a and a.get("name")
        ]
        if not artists and entity.get("subtitle"):
            artists = [s.strip() for s in str(entity["subtitle"]).split(",") if s.strip()]
        release_year = str((entity.get("releaseDate") or {}).get("isoString") or "")[:4]
        track = SpotifyTrack(
            title=title,
            artists=artists or ["Artista Desconhecido"],
            album="",
            duration_ms=entity.get("duration"),
            cover_url=cover_url,
            release_year=release_year,
            spotify_id=item_id,
        )
        return SpotifyCollectionInfo(
            url=url,
            kind="track",
            name=f"{track.artist_str} - {track.title}",
            owner=track.artist_str,
            cover_url=cover_url,
            tracks=[track],
            total_reported=1,
            truncated_at_100=False,
            source_mode="preview",
        )

    # Playlist ou Álbum via embed público
    col_name = (entity.get("name") or entity.get("title") or "Playlist Spotify").strip()
    owner = (entity.get("subtitle") or "").strip()
    raw_list = entity.get("trackList") or []
    tracks: list[SpotifyTrack] = []
    for idx, item in enumerate(raw_list, start=1):
        title = (item.get("title") or "").strip()
        if not title:
            continue
        subtitle = (item.get("subtitle") or "").replace("\xa0", " ")
        artists = [a.strip() for a in subtitle.split(",") if a.strip()] or ["Artista Desconhecido"]
        tracks.append(
            SpotifyTrack(
                title=title,
                artists=artists,
                album=col_name if kind == "album" else "",
                duration_ms=item.get("duration"),
                cover_url=cover_url,
                track_number=idx,
                spotify_id=str(item.get("uid") or ""),
            )
        )

    # A preview pública do Spotify corta playlists em 100 itens
    truncated = kind == "playlist" and len(tracks) >= 100
    return SpotifyCollectionInfo(
        url=url,
        kind=kind,
        name=col_name,
        owner=owner,
        cover_url=cover_url,
        tracks=tracks,
        total_reported=len(tracks),
        truncated_at_100=truncated,
        source_mode="preview",
    )


def fetch_spotify_info(
    url: str,
    status_callback: Callable[[str], None] | None = None,
) -> SpotifyCollectionInfo:
    """Consulta metadados do Spotify. Usa API oficial (sem limite de 100) se configurada."""
    kind, item_id = parse_spotify_url(url)
    cid, csec = load_spotify_credentials()
    if cid and csec:
        # Playlists na API 2026 precisam de conta conectada (OAuth2); sem isso, faz fallback limpo para preview
        if kind == "playlist" and not has_spotify_user_auth():
            logger.info("Playlist sem OAuth2 conectado ainda; usando preview pública.")
            return fetch_via_public_preview(url, kind, item_id)
        try:
            logger.info("Consultando Spotify (%s:%s) via API Oficial...", kind, item_id)
            return fetch_via_official_api(url, kind, item_id, cid, csec, status_callback=status_callback)
        except Exception as exc:
            # Se a API recusar playlist de terceiros em Development Mode (HTTP 403), cai para preview pública
            if kind == "playlist" and ("403" in str(exc) or "401" in str(exc)):
                logger.warning("API retornou %s para playlist; usando preview pública como alternativa.", exc)
                return fetch_via_public_preview(url, kind, item_id)
            raise

    logger.info("Consultando Spotify (%s:%s) via preview pública...", kind, item_id)
    return fetch_via_public_preview(url, kind, item_id)


# ------------------------------------------------------------------
# Importação de Playlist via CSV (Exportify etc. — sem limite de 100)
# ------------------------------------------------------------------
def load_tracks_from_csv(csv_path: Path) -> SpotifyCollectionInfo:
    """Importa uma playlist de qualquer tamanho (200, 1000+ músicas) a partir de um CSV."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Arquivo CSV não encontrado: {csv_path}")

    tracks: list[SpotifyTrack] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("Arquivo CSV vazio ou sem cabeçalho.")

        # Normaliza nomes de colunas (suporta Exportify em inglês e formatos simples em português)
        field_map = {col.strip().lower(): col for col in reader.fieldnames if col}

        def _pick(row: dict[str, Any], candidates: list[str]) -> str:
            for c in candidates:
                orig = field_map.get(c)
                if orig and row.get(orig):
                    return str(row[orig]).strip()
            return ""

        for idx, row in enumerate(reader, start=1):
            title = _pick(row, ["track name", "nome da música", "musica", "música", "title", "name", "track"])
            if not title:
                continue
            artist_raw = _pick(
                row,
                ["artist name(s)", "artist name", "artista", "artistas", "artists", "artist"],
            )
            artists = [
                a.strip()
                for a in re.split(r"[;,]", artist_raw)
                if a.strip()
            ] or ["Artista Desconhecido"]
            album = _pick(row, ["album name", "album", "álbum"])
            dur_str = _pick(row, ["duration (ms)", "duration_ms", "duração (ms)"])
            dur_ms = int(dur_str) if dur_str.isdigit() else None
            rel_date = _pick(row, ["release date", "album release date", "ano", "year"])
            rel_year = rel_date[:4] if len(rel_date) >= 4 else ""

            tracks.append(
                SpotifyTrack(
                    title=title,
                    artists=artists,
                    album=album,
                    duration_ms=dur_ms,
                    track_number=idx,
                    release_year=rel_year,
                )
            )

    if not tracks:
        raise ValueError(
            "Nenhuma música encontrada no CSV. Verifique se o arquivo tem colunas como "
            "'Track Name' e 'Artist Name(s)' (padrão Exportify)."
        )

    return SpotifyCollectionInfo(
        url=str(csv_path),
        kind="csv",
        name=csv_path.stem,
        owner="Importado via CSV",
        cover_url=None,
        tracks=tracks,
        total_reported=len(tracks),
        truncated_at_100=False,
        source_mode="csv",
    )


# ------------------------------------------------------------------
# Download inteligente via YouTube/YT Music + Tags/Capa via mutagen
# ------------------------------------------------------------------
def _select_best_youtube_match(track: SpotifyTrack, ydl: yt_dlp.YoutubeDL) -> str:
    """Pesquisa até 5 resultados no YouTube e escolhe o mais próximo da duração real no Spotify."""
    query = f"ytsearch5:{track.search_query} audio"
    res = ydl.extract_info(query, download=False)
    entries = [e for e in (res.get("entries") or []) if e] if res else []
    if not entries:
        raise RuntimeError(f"Nenhum áudio correspondente encontrado no YouTube para '{track.search_query}'.")

    if not track.duration_ms:
        return str(entries[0].get("webpage_url") or entries[0].get("url"))

    target_sec = track.duration_ms / 1000.0
    best_entry = entries[0]
    best_score = float("inf")

    for entry in entries:
        dur = entry.get("duration")
        if not dur:
            continue
        diff = abs(float(dur) - target_sec)
        # Pequeno bônus para canais "Topic" (YouTube Music oficial)
        uploader = (entry.get("uploader") or "").lower()
        bonus = -3.0 if "topic" in uploader else 0.0
        score = diff + bonus
        if score < best_score:
            best_score = score
            best_entry = entry

    return str(best_entry.get("webpage_url") or best_entry.get("url"))


def _embed_spotify_tags(audio_path: Path, track: SpotifyTrack, cover_bytes: bytes | None) -> None:
    """Grava metadados oficiais do Spotify e capa do álbum no arquivo final via mutagen."""
    ext = audio_path.suffix.lower()
    try:
        if ext == ".mp3":
            try:
                tags = ID3(str(audio_path))
            except ID3NoHeaderError:
                tags = ID3()
            tags["TIT2"] = TIT2(encoding=3, text=track.title)
            tags["TPE1"] = TPE1(encoding=3, text=track.artist_str)
            if track.album:
                tags["TALB"] = TALB(encoding=3, text=track.album)
            if track.track_number:
                tags["TRCK"] = TRCK(encoding=3, text=str(track.track_number))
            if track.release_year:
                tags["TDRC"] = TDRC(encoding=3, text=track.release_year)
            if cover_bytes:
                tags.delall("APIC")
                tags.add(
                    APIC(
                        encoding=3,
                        mime="image/jpeg",
                        type=3,
                        desc="Cover",
                        data=cover_bytes,
                    )
                )
            tags.save(str(audio_path), v2_version=3)

        elif ext == ".m4a":
            mp4 = MP4(str(audio_path))
            mp4["\xa9nam"] = [track.title]
            mp4["\xa9ART"] = [track.artist_str]
            if track.album:
                mp4["\xa9alb"] = [track.album]
            if track.release_year:
                mp4["\xa9day"] = [track.release_year]
            if track.track_number:
                mp4["trkn"] = [(track.track_number, 0)]
            if cover_bytes:
                mp4["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
            mp4.save()

        elif ext == ".flac":
            flac = FLAC(str(audio_path))
            flac["title"] = track.title
            flac["artist"] = track.artist_str
            if track.album:
                flac["album"] = track.album
            if track.release_year:
                flac["date"] = track.release_year
            if track.track_number:
                flac["tracknumber"] = str(track.track_number)
            if cover_bytes:
                flac.clear_pictures()
                pic = Picture()
                pic.type = 3
                pic.mime = "image/jpeg"
                pic.desc = "Cover"
                pic.data = cover_bytes
                flac.add_picture(pic)
            flac.save()
    except Exception as exc:
        logger.warning("Não foi possível gravar metadados em %s: %s", audio_path.name, exc)


def download_spotify_collection(
    collection: SpotifyCollectionInfo,
    base_output_dir: Path,
    *,
    audio_codec: str = "mp3",
    audio_quality: str = "320",
    skip_existing: bool = True,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> SpotifyDownloadResult:
    """Baixa todas as músicas de uma música/álbum/playlist do Spotify com capa e tags."""
    if not collection.tracks:
        return SpotifyDownloadResult(success=False, message="Nenhuma música encontrada para baixar.")

    binaries = ensure_binaries_in_path()
    ffmpeg_dir = str(Path(binaries["ffmpeg"]).parent) if binaries.get("ffmpeg") else None

    if collection.kind == "track":
        target_dir = base_output_dir
    else:
        target_dir = base_output_dir / _sanitize_filename(collection.name, max_len=80)
    target_dir.mkdir(parents=True, exist_ok=True)

    downloaded: list[Path] = []
    skipped: list[Path] = []
    failed: list[tuple[str, str]] = []
    cover_cache: dict[str, bytes | None] = {}

    total = len(collection.tracks)
    digits = max(2, len(str(total)))
    codec_clean = audio_codec.lower().lstrip(".")

    search_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
    }
    if ffmpeg_dir:
        search_opts["ffmpeg_location"] = ffmpeg_dir

    with yt_dlp.YoutubeDL(search_opts) as search_ydl:
        for idx, track in enumerate(collection.tracks, start=1):
            if cancel_event and cancel_event.is_set():
                return SpotifyDownloadResult(
                    success=False,
                    downloaded=downloaded,
                    skipped=skipped,
                    failed=failed,
                    output_dir=target_dir,
                    message=f"Download cancelado ({len(downloaded)} baixada(s) até o momento).",
                )

            base_pct = ((idx - 1) / total) * 100.0
            prefix = f"[{idx}/{total}] {track.artist_str} - {track.title}"

            if collection.kind == "track":
                stem = _sanitize_filename(f"{track.artist_str} - {track.title}")
            else:
                stem = _sanitize_filename(f"{idx:0{digits}d} - {track.artist_str} - {track.title}")

            expected_path = target_dir / f"{stem}.{codec_clean}"
            if skip_existing and expected_path.is_file() and expected_path.stat().st_size > 0:
                skipped.append(expected_path)
                if progress_callback:
                    progress_callback((idx / total) * 100.0, f"{prefix} — já baixada (pulando)")
                continue

            if progress_callback:
                progress_callback(base_pct, f"{prefix} — buscando melhor áudio...")

            try:
                yt_url = _select_best_youtube_match(track, search_ydl)

                def _hook(d: dict[str, Any], b_pct: float = base_pct, pfx: str = prefix) -> None:
                    if cancel_event and cancel_event.is_set():
                        raise SpotifyCancelledError()
                    if d.get("status") == "downloading":
                        tot_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                        dl_b = d.get("downloaded_bytes") or 0
                        frac = (dl_b / tot_b) if tot_b > 0 else 0.0
                        overall = b_pct + (frac * (100.0 / total))
                        if progress_callback:
                            progress_callback(min(overall, 99.5), f"{pfx} — baixando ({frac * 100:.0f}%)")

                dl_opts: dict[str, Any] = {
                    "format": "bestaudio/best",
                    "outtmpl": str(target_dir / f"{stem}.%(ext)s"),
                    "windowsfilenames": True,
                    "noplaylist": True,
                    "quiet": True,
                    "no_warnings": True,
                    "retries": 4,
                    "fragment_retries": 4,
                    "progress_hooks": [_hook],
                    "postprocessors": [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": codec_clean,
                            "preferredquality": str(audio_quality),
                        }
                    ],
                }
                if ffmpeg_dir:
                    dl_opts["ffmpeg_location"] = ffmpeg_dir

                with yt_dlp.YoutubeDL(dl_opts) as dl_ydl:
                    dl_ydl.download([yt_url])

                if expected_path.is_file():
                    # Baixa capa (com cache para não baixar a mesma capa 300 vezes numa playlist)
                    cover_bytes = None
                    if track.cover_url:
                        if track.cover_url not in cover_cache:
                            try:
                                r = requests.get(track.cover_url, timeout=10)
                                cover_cache[track.cover_url] = r.content if r.status_code == 200 else None
                            except Exception:
                                cover_cache[track.cover_url] = None
                        cover_bytes = cover_cache[track.cover_url]

                    _embed_spotify_tags(expected_path, track, cover_bytes)
                    downloaded.append(expected_path)
                else:
                    failed.append((track.search_query, "Arquivo final não encontrado após conversão."))

            except SpotifyCancelledError:
                return SpotifyDownloadResult(
                    success=False,
                    downloaded=downloaded,
                    skipped=skipped,
                    failed=failed,
                    output_dir=target_dir,
                    message=f"Download cancelado ({len(downloaded)} baixada(s) até o momento).",
                )
            except Exception as exc:
                logger.warning("Falha na faixa '%s': %s", track.search_query, exc)
                failed.append((track.search_query, str(exc)))

    if progress_callback:
        progress_callback(
            100.0,
            f"Concluído! {len(downloaded)} baixada(s), {len(skipped)} pulada(s), {len(failed)} erro(s).",
        )

    ok = len(downloaded) > 0 or len(skipped) > 0
    return SpotifyDownloadResult(
        success=ok,
        downloaded=downloaded,
        skipped=skipped,
        failed=failed,
        output_dir=target_dir,
        message=(
            f"Finalizado! {len(downloaded)} música(s) baixada(s)"
            + (f", {len(skipped)} já existente(s)" if skipped else "")
            + (f", {len(failed)} com erro" if failed else "")
            + "."
        ),
    )
