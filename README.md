# Estúdio de Mídia Local — Downloader YouTube, Spotify & Conversor Universal

Aplicativo desktop 100% local e gratuito para Windows, construído em Python com interface moderna em tema escuro (`CustomTkinter`), que reúne três ferramentas em um só lugar:

1. **Downloader YouTube (`yt-dlp` + `FFmpeg` + `Deno`):**
   - Baixa vídeos em 720p, 1080p, 2K e 4K (com junção automática de vídeo + áudio), **lives em andamento** (gravando a partir de agora ou desde o início via DVR, com progresso em tempo real e botão **Parar e Salvar Live** sem corromper o arquivo), playlists inteiras, legendas embutidas e extração apenas de áudio (MP3 320 kbps, M4A, WAV) com capa e metadados.
   - Suporte opcional ao acelerador `aria2c`.
2. **Spotify — Músicas, Álbuns & Playlists (`API Oficial OAuth2` + `yt-dlp` + `mutagen`):**
   - Baixa músicas individuais, álbuns e playlists completas (incluindo playlists com **mais de 100 músicas** usando paginação oficial via OAuth2 ou importação de CSV).
   - Grava capa oficial, título, artista, álbum e número da faixa nos formatos MP3 (320 kbps), M4A, FLAC ou WAV, com retomada automática pulando músicas já baixadas.
3. **Conversor Universal (`FFmpeg` + `ffprobe` + aceleração `NVIDIA NVENC`):**
   - Converte entre MP4 (H.264/AAC universal), MKV (cópia direta sem perda), WEBM, MP3, WAV, FLAC e GIF otimizado — aceitando `.mp4`, `.mkv`, `.avi`, `.mov`, `.mpg`, `.mpeg`, `.webm`, `.vob`, áudios e muito mais.
   - Preserva sempre os arquivos originais intactos (saída gravada em `convertidos/`).
   - Detecta automaticamente placas de vídeo NVIDIA com suporte a `h264_nvenc` (com fallback automático para CPU).

---

## Como executar pelo código-fonte

### Pré-requisitos
- Python 3.11+ (Windows 10/11 64 bits)
- `FFmpeg` / `ffprobe` e `Deno` disponíveis no `PATH` ou em `_tecnico/bin/` (`aria2c` opcional)

### Instalação local

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\main.py
```

---

## Estrutura de Pastas

- `src/` — Código-fonte modular (`app.py`, `downloader.py`, `spotify.py`, `converter.py`, `utils.py`, `main.py`).
- `assets/` — Ícone personalizado do aplicativo (`icone.ico` e `icone.png`).
- `perfis.json` — Perfis configuráveis de download e conversão.
- `downloads/` — Destino padrão dos downloads do YouTube e Spotify (`downloads/Spotify/`).
- `entrada/` — Pasta de leitura para arquivos locais a converter (somente leitura pelo app).
- `convertidos/` — Destino dos arquivos convertidos.

## Privacidade e Segurança

- Todo o processamento é feito **100% localmente** no computador do usuário.
- Nenhuma credencial pessoal acompanha este repositório; para baixar playlists do Spotify com mais de 100 músicas, cada usuário configura suas próprias chaves gratuitas da API Oficial do Spotify direto na aba **Spotify** do aplicativo (salvas apenas localmente em `spotify_credenciais.json`).
