# Estúdio de Mídia Local

Aplicativo gratuito e **100% local** para Windows (64 bits) com interface moderna em tema escuro para baixar vídeos, lives, músicas, fotos e converter formatos — **sem anúncios, sem sites suspeitos e sem enviar seus arquivos para servidores externos**.

---

## Como Usar (Para Qualquer Pessoa — Sem Precisar Programar)

As versões prontas para Windows já vêm com todas as ferramentas embutidas (`FFmpeg`, `ffprobe`, `Deno` e `aria2c`). Você não precisa instalar Python nem nada extra!

### Opção 1 — Versão Portátil (Sem Instalar)
Ideal se você não quer instalar nada no computador ou quer levar num pendrive:
1. Baixe o arquivo **`EstudioDeMidia_Portatil.zip`**.
2. Clique com o botão direito no `.zip` e escolha **"Extrair Tudo..."**.
3. Abra a pasta extraída e dê **dois cliques em `EstudioDeMidia.exe`**. Pronto!

### Opção 2 — Versão com Instalador (Igual a Outros Programas)
Ideal para uso no dia a dia, com atalho na Área de Trabalho e no Menu Iniciar:
1. Baixe e abra **`EstudioDeMidia_Instalador.exe`**.
2. Clique em **Avançar → Instalar** *(não pede senha de administrador!)*.
3. Abra pelo ícone **Estúdio de Mídia Local** na Área de Trabalho ou no Menu Iniciar.

---

## O que o Programa Faz (4 Abas)

| Plataforma / Recurso | O que você pode baixar ou fazer | Onde fica salvo |
| :--- | :--- | :--- |
| **YouTube** | Vídeos até **4K**, playlists inteiras, legendas embutidas, apenas áudio (`MP3 320k / M4A / WAV`) e **Lives em andamento** (gravar de agora ou desde o início via DVR, com botão **Parar e Salvar Live**). | `downloads/` |
| **Twitch** | **VODs completos**, **Clipes** e **Lives ao vivo** (com contador de tempo/tamanho em tempo real e parada segura sem corromper o vídeo). | `downloads/Twitch/` |
| **Kick** | **VODs**, **Clipes** e **Lives ao vivo** com parada segura pelo botão **Parar e Salvar Live**. | `downloads/Kick/` |
| **TikTok** | Vídeos individuais priorizando automaticamente a versão **sem marca d'água**. | `downloads/TikTok/` |
| **Instagram** | **Imagens** (posts únicos e **carrosséis completos**), **Vídeos**, **Reels** e **Stories** (suporte opcional a `cookies.txt` local). | `downloads/Instagram/` |
| **Spotify** | Músicas, álbuns e **playlists completas (+100 músicas)** em `MP3 320k / M4A / FLAC / WAV` com capa e metadados oficiais + retomada automática. | `downloads/Spotify/` |
| **Conversor Universal** | Converte vídeos e áudios locais (`.mp4`, `.mkv`, `.avi`, `.mov`, `.mpg`, `.mpeg`, `.vob`, `.webm`, `.mp3`, `.wav`, `.flac`, etc.) para **MP4 universal (H.264/AAC)**, **MKV**, **WEBM**, **MP3**, **WAV**, **FLAC** e **GIF**, com aceleração **NVIDIA NVENC** e **sem alterar seus arquivos originais**. | `convertidos/` *(lê de `entrada/`)* |

---

## Como Configurar Stories do Instagram (`cookies.txt` — Opcional)

Posts públicos e Reels funcionam direto pelo link. Para baixar **Stories** ou conteúdos de perfis privados que você segue, o Instagram exige que você esteja logado:

1. No seu navegador (Chrome, Edge ou Firefox), instale uma extensão confiável de exportação no formato Netscape (ex: *Get cookies.txt LOCALLY*) e entre no `instagram.com`.
2. Exporte o arquivo **`cookies.txt`** para o seu computador.
3. No aplicativo, vá na aba **Redes & Lives** e clique no botão **"Carregar cookies.txt"** no canto superior direito.
4. Quando não precisar mais, basta clicar em **"Limpar"** para apagar a cópia local.

> **Privacidade garantida:** o `cookies.txt` (assim como suas chaves opcionais do Spotify) fica guardado **somente no seu computador**, é bloqueado pelo `.gitignore` e nunca é enviado a nenhum servidor de terceiros.

---

## Como Executar pelo Código-Fonte (Desenvolvedores)

### Pré-requisitos
- Windows 10/11 (64 bits) com Python 3.11+ (testado em Python 3.14)
- `FFmpeg` / `ffprobe` e `Deno` no `PATH` ou em `_tecnico/bin/` (`aria2c` opcional)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\main.py
```

### Estrutura do Projeto
- `src/` — Código modular: `app.py` (GUI CustomTkinter), `downloader.py` (YouTube + motor seguro de lives), `social.py` (Twitch, Kick, TikTok e Instagram), `spotify.py` (Spotify + paginação OAuth2), `converter.py` (FFmpeg/ffprobe + NVENC), `utils.py` e `main.py`.
- `assets/` — Ícone personalizado (`icone.ico`).
- `perfis.json` — Perfis configuráveis de download e conversão.
