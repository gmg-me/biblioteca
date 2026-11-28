# Leitor Thalita

Audiolivros dos seus ebooks narrados pela **Thalita Multilingual** (`pt-BR-ThalitaMultilingualNeural`, voz neural da Microsoft via `edge-tts`), com texto sincronizado frase a frase. Tudo gratuito e sem Mac ligado.

```
iPhone (PWA)  ── envia o ebook ──►  repo privado /entrada
                                         │ push dispara o GitHub Actions
                                         ▼
                          gerador/narrar.py (extrai texto → edge-tts → MP3 + tempos)
                                         │ commit em /biblioteca (a cada ~4 min)
iPhone (PWA)  ◄── baixa via API com token ┘   (áudio fica em cache → ouve offline)
```

- **Formatos:** EPUB, PDF (com texto), DOCX, TXT, MD, HTML nativos; MOBI, AZW3, FB2, RTF, ODT etc. via Calibre (instalado sob demanda no runner). PDF escaneado precisa de OCR antes.
- **Leitor:** tema sépia, rolagem contínua, abre de onde parou, barra de progresso, biblioteca só com títulos, destaque da frase narrada, toque numa frase = toca dali, 0,8×–2×, controles na tela de bloqueio.
- **Privacidade:** os livros ficam só no repo **privado**. O GitHub Pages publica apenas a pasta `app/` (código).

## 1. Pré-requisito: GitHub Pro grátis (Student Developer Pack)

Pages a partir de repo privado exige Pro. Com e-mail da faculdade: <https://education.github.com/pack>.
Sem Pro? Veja a seção **Alternativa sem Pro**.

## 2. Criar o repositório (uma vez, no terminal)

```bash
# dependências: git + GitHub CLI   (Mac: brew install gh | Linux: sudo apt install gh)
gh auth login                       # login via navegador
cd leitor-thalita
git init -b main
git add -A && git commit -m "Leitor Thalita"
gh repo create biblioteca --private --source=. --push
#   --private  → livros não ficam públicos
#   --source=. → usa a pasta atual
#   --push     → envia o commit inicial
```

## 3. Ligar o Pages

No repo: **Settings → Pages → Source: GitHub Actions**. Depois: **Actions → publicar-app → Run workflow**.
O endereço vai ser `https://SEU_USUARIO.github.io/biblioteca/`.

## 4. Criar o token (só para este repo)

<https://github.com/settings/personal-access-tokens/new>
- Repository access: **Only select repositories → biblioteca**
- Permissions: **Contents: Read and write** · **Actions: Read and write**
- Expiração: até 1 ano (depois é só gerar outro e colar em Configurações)

## 5. Instalar no iPhone

Abra o endereço do Pages no **Safari → Compartilhar → Adicionar à Tela de Início**. Abra **pelo ícone** (o app instalado tem armazenamento separado do Safari) e preencha usuário, `biblioteca` e o token.

## Uso

- **Adicionar:** escolha o arquivo (Arquivos/iCloud Drive/Downloads). Narração começa em ~1 min; os primeiros capítulos ficam ouvíveis em poucos minutos, o resto vai entrando.
- **Offline:** Aa → *Baixar para ouvir offline*. Capítulos ouvidos também ficam em cache automaticamente.
- **Apagar:** Editar → Apagar (dispara o workflow que remove os arquivos).
- **Pelo computador:** também dá para jogar arquivos em `entrada/` direto no site do GitHub (*Add file → Upload files*).

## Ajustes — `config.json`

| chave | padrão | efeito |
|---|---|---|
| `voz` | `pt-BR-ThalitaMultilingualNeural` | qualquer voz de `edge-tts --list-voices` |
| `velocidade` | `+0%` | velocidade gravada (prefira mudar no player) |
| `tom` | `+0Hz` | tom |
| `capitulos_em_paralelo` | 3 | ↑ mais rápido, ↑ risco de bloqueio temporário |
| `max_palavras_por_faixa` | 8000 | capítulos maiores são divididos (~55 min / ~20 MB por faixa) |

A Thalita *Multilingual* detecta o idioma sozinha: livros em inglês saem com sotaque/pronúncia em inglês na mesma voz.

## Limites (todos gratuitos)

- **Actions (repo privado):** 2.000 min/mês (3.000 com Pro). Cada job tem teto de 6 h; se um livro enorme não terminar, rode o workflow de novo: ele continua de onde parou.
- **Espaço:** MP3 a 48 kbps ≈ 21 MB/hora → livro de 10 h ≈ 215 MB. O GitHub recomenda repo < 5 GB; apague livros já ouvidos. O workflow usa checkout esparso, então o tamanho do repo não deixa a narração lenta.
- **edge-tts** usa o serviço de leitura em voz alta do Microsoft Edge, que não é uma API oficial. Pode mudar ou parar sem aviso; se isso acontecer, atualize o pacote (`edge-tts` no `requirements.txt`) ou troque para o Azure Speech (camada gratuita F0, 500 mil caracteres/mês).

## Testar o gerador sem rede

```bash
pip install -r gerador/requirements.txt          # + ffmpeg no sistema
cp meu-livro.epub entrada/
python gerador/narrar.py --simular                # gera áudio mudo + tempos simulados
python -m http.server -d app 8000                 # só a interface (dados vêm do GitHub)
```

## Alternativa sem Pro

1. Repo **privado** `biblioteca` com tudo, como acima (narração funciona igual).
2. Repo **público** `leitor` só com o conteúdo de `app/` na raiz → Settings → Pages → *Deploy from a branch* → `main` / `/ (root)`.
3. No app, configure o repositório `biblioteca` (o privado). O app público não contém nenhum livro nem token.
