# Contexto do Projeto — Downloader YouTube & Conversor Universal Local

Este arquivo define as regras permanentes, a estrutura de pastas e a arquitetura técnica deste projeto. Siga estas diretrizes em todas as conversas futuras.

## Regras Permanentes

1. **Preservação de arquivos originais:** Nunca altere, mova ou apague os arquivos originais colocados em `entrada/` (ou qualquer arquivo escolhido pelo usuário para conversão). Toda saída convertida deve ser gravada em `convertidos/` (ou pasta de destino explícita), sem sobrescrever silenciosamente originais.
2. **Aprovação antes de instalar:** Antes de instalar qualquer programa, pacote ou alterar configurações do computador, mostre exatamente o que será instalado e aguarde o "ok" do usuário.
3. **Segurança e transparência:** Não use privilégios de administrador sem explicar antes o motivo. Não rode scripts de terceiros desconhecidos sem mostrar o código primeiro.
4. **Métodos oficiais:** Use somente ferramentas gratuitas, de código aberto e obtidas por canais oficiais (`winget`, PyPI, repositórios oficiais).
5. **100% local e privado:** Todo processamento acontece localmente. Nenhum link, histórico ou arquivo de mídia deve ser enviado a servidores externos além da conexão direta necessária do `yt-dlp` para baixar o vídeo solicitado.
6. **Validação prática:** Só afirme que algo funcionou depois de testar na prática e verificar o resultado e as versões instaladas.
7. **Comunicação simples:** Fale em português simples, direto e sem jargão técnico desnecessário. Tome decisões com padrões seguros, modernos e estáveis (como MP4 H.264/AAC e junção automática de vídeo + áudio) e explique de forma simples.

## Estrutura de Pastas

- `downloads/` — Vídeos e áudios baixados do YouTube.
- `entrada/` — Pasta onde o usuário coloca arquivos locais para converter (somente leitura pelo app).
- `convertidos/` — Arquivos convertidos pelo conversor universal.
- `src/` — Código-fonte Python do aplicativo.
- `_tecnico/` — Logs de execução (`_tecnico/logs/`), arquivos de testes automatizados (`_tecnico/testes/`) e binários portáteis se necessário.
- `.venv/` — Ambiente virtual Python isolado do projeto.
- `perfis.json` — Perfis configuráveis de download e conversão.
- `assets/` — Ícone personalizado do aplicativo (`assets/icone.ico` e `assets/icone.png`).
- `EstudioDeMidia.exe` — Executável principal do Windows com ícone próprio (sem janela preta de terminal), compilado via PyInstaller.
- `Abrir_Aplicativo.bat` — Atalho alternativo para iniciar diretamente pelo Python do `.venv/`.

## Arquitetura do Código (`src/`)

- `src/utils.py` — Carregamento de `perfis.json`, localização automática de binários (`ffmpeg`, `ffprobe`, `deno`, `aria2c`), detecção de suporte NVENC (GPU NVIDIA), formatação de tempo/tamanho, geração de nomes seguros sem sobrescrever arquivos e sistema de logs em `_tecnico/logs/`.
- `src/downloader.py` — Motor de busca de metadados e download usando `yt-dlp` (suporte a vídeo único, playlists, seleção de resolução real ou perfil, legendas embutidas, capa/metadados via `mutagen`, `deno` para desafios do YouTube e `aria2c` opcional, com progresso em tempo real e cancelamento seguro).
- `src/spotify.py` — Motor de consulta e download de músicas, álbuns e playlists do Spotify. Usa a API oficial do Spotify (com paginação automática em lotes de 100 seguindo o campo `next` para playlists com mais de 100 músicas e tratamento de HTTP 429), com fallback para preview pública (música única e listas até 100) e importação de CSV (Exportify) de qualquer tamanho. Baixa o áudio mais fiel via `yt-dlp` e grava capa/metadados oficiais via `mutagen`.
- `src/converter.py` — Motor de conversão universal usando `ffprobe` (duração real e inspeção de codecs) e `ffmpeg` (modo "Conversão Rápida / Cópia de fluxo" quando compatível ou "Re-encodar para compatibilidade máxima" com suporte a `h264_nvenc` + fallback automático para `libx264`, além de GIF com paleta de cores otimizada, progresso real e cancelamento seguro).
- `src/app.py` — Interface gráfica moderna em tema escuro construída com `CustomTkinter` e `Pillow`, organizada em três abas:
  - **Aba 1: Downloader YouTube** (link, busca de informações com capa/título/duração/resoluções, seletor de qualidade/perfil, opção de legendas, progresso em tempo real e botão para abrir `downloads/`).
  - **Aba 2: Spotify (Músicas & Playlists)** (link de música/álbum/playlist ou importação de CSV, configuração local da API Oficial do Spotify para superar o limite de 100 músicas da preview, escolha de formato MP3/M4A/FLAC/WAV, retomada automática pulando já baixadas e botão para abrir `downloads/Spotify/`).
  - **Aba 3: Conversor Universal** (leitura automática de `entrada/` + seletor manual de arquivos, escolha de formato, modo rápido vs compatibilidade máxima, progresso real via `ffprobe` e botão para abrir `convertidos/`).
- `src/main.py` — Ponto de entrada do aplicativo.
