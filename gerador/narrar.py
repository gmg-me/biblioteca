"""Narra os livros de entrada/ com a voz Thalita Multilingual (edge-tts) e grava em biblioteca/<slug>/.

Saída por livro:
  texto.json      {titulo, autor, capitulos: [{titulo, paras: [str]}]}
  cap-NNN.mp3     áudio do capítulo (o título do capítulo é narrado primeiro)
  cap-NNN.json    {dur, segs: [[p, ini, fim, t0, t1], ...]}  p=-1 é o título; ini/fim = caracteres; t em segundos
biblioteca.json   índice lido pela PWA

Uso:
  python gerador/narrar.py                 # processa tudo em entrada/
  python gerador/narrar.py --apagar slug   # remove um livro
  python gerador/narrar.py --simular       # sem rede: áudio mudo, para testar extração/sincronia
"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(__file__))
from extrair import extrair  # noqa: E402

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRADA = os.path.join(RAIZ, "entrada")
BIB = os.path.join(RAIZ, "biblioteca")
INDICE = os.path.join(RAIZ, "biblioteca.json")
CFG = json.load(open(os.path.join(RAIZ, "config.json"), encoding="utf-8"))
NO_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"
INTERVALO_COMMIT = 20  # s: publica o progresso; a 1ª faixa é publicada na hora


# ---------------------------------------------------------------- git
def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=RAIZ, check=check, capture_output=True, text=True)


def publicar(msg):
    if not NO_ACTIONS:
        return
    git("add", "--sparse", "-A", "--", ".")
    if not git("diff", "--cached", "--quiet", check=False).returncode:
        return
    git("commit", "-q", "-m", msg)
    for tentativa in range(5):
        if git("push", "-q", check=False).returncode == 0:
            return
        git("pull", "-q", "--rebase", "-X", "theirs", check=False)  # usuário enviou outro livro no meio
        time.sleep(3 * (tentativa + 1))
    raise RuntimeError("push falhou")


# ---------------------------------------------------------------- índice
def ler_indice():
    try:
        return json.load(open(INDICE, encoding="utf-8"))
    except FileNotFoundError:
        return {"livros": []}


def salvar_indice(idx):
    limpo = {"livros": [{k: v for k, v in l.items() if not k.startswith("_")} for l in idx["livros"]]}
    with open(INDICE, "w", encoding="utf-8") as f:
        json.dump(limpo, f, ensure_ascii=False, indent=1)


def entrada_do_livro(idx, slug):
    for l in idx["livros"]:
        if l["slug"] == slug:
            return l
    l = {"slug": slug}
    idx["livros"].insert(0, l)
    return l


def slugify(nome):
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "livro"


# ---------------------------------------------------------------- sincronia texto ↔ áudio
def mapear(blocos, frases):
    """blocos: [titulo, p0, p1...]; frases: [(texto, t0, t1)] → segs [p, ini, fim, t0, t1]."""
    cheio, inicios = "", []
    for b in blocos:
        inicios.append(len(cheio))
        cheio += b + "\n"
    cursor, segs = 0, []
    for texto, t0, t1 in frases:
        alvo = texto.strip()
        if not alvo:
            continue
        a, n = -1, len(alvo)
        for busca, tam in ((alvo, n), (alvo.rstrip(".!?…;: "), None), (alvo[:25], n)):
            if not busca:
                continue
            pos = cheio.find(busca, cursor)
            if 0 <= pos <= cursor + 3000:
                a, n = pos, tam or len(busca)
                break
        if a < 0:
            continue
        b = min(a + n, len(cheio))
        cursor = b
        for i, ini in enumerate(inicios):  # uma frase pode atravessar parágrafos
            fim_bloco = ini + len(blocos[i])
            s, e = max(a, ini), min(b, fim_bloco)
            if s < e:
                segs.append([i - 1, s - ini, e - ini, round(t0, 2), round(t1, 2)])
    return segs


async def sintetizar(texto, mp3, simular=False):
    """Retorna lista de frases (texto, t0, t1) e duração em segundos."""
    if simular:
        frases, t = [], 0.0
        for fr in re.findall(r"[^.!?\n]+[.!?]*", texto):
            d = max(0.4, len(fr.split()) * 0.35)
            frases.append((fr, t, t + d))
            t += d
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                        "-t", f"{t:.2f}", "-b:a", "48k", mp3], check=True)
        return frases, t

    import edge_tts

    com = edge_tts.Communicate(texto, CFG["voz"], rate=CFG["velocidade"], pitch=CFG["tom"],
                               boundary="SentenceBoundary", receive_timeout=120)
    frases, nbytes = [], 0
    with open(mp3 + ".part", "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
                nbytes += len(ch["data"])
            elif ch["type"] == "SentenceBoundary":
                t0 = ch["offset"] / 1e7
                frases.append((ch["text"], t0, t0 + ch["duration"] / 1e7))
    if nbytes == 0:
        raise RuntimeError("nenhum áudio recebido")
    os.replace(mp3 + ".part", mp3)
    dur = nbytes * 8 / 48000  # saída do Edge é MP3 CBR 48 kbps
    # o fim de cada frase vai até o início da próxima (sem "buracos" no destaque)
    frases = [(tx, t0, frases[i + 1][1] if i + 1 < len(frases) else dur) for i, (tx, t0, _) in enumerate(frases)]
    return frases, dur


async def narrar_capitulo(pasta, n, cap, simular):
    blocos = [cap["titulo"]] + cap["paras"]
    # o título só é narrado na 1ª faixa do capítulo
    texto = (cap["titulo"] + ".\n\n" if cap.get("parte", 1) == 1 else "") + "\n\n".join(cap["paras"])
    mp3 = os.path.join(pasta, f"cap-{n:03d}.mp3")
    for tentativa in range(6):
        try:
            frases, dur = await sintetizar(texto, mp3, simular)
            break
        except Exception as e:  # noqa: BLE001
            if tentativa == 5:
                raise
            espera = 10 * 2 ** tentativa
            print(f"  cap {n}: {type(e).__name__}: {e} — tentando de novo em {espera}s", flush=True)
            await asyncio.sleep(espera)
    with open(os.path.join(pasta, f"cap-{n:03d}.json"), "w", encoding="utf-8") as f:
        json.dump({"dur": round(dur, 2), "segs": mapear(blocos, frases)}, f, ensure_ascii=False, separators=(",", ":"))
    return n, round(dur, 2)


# ---------------------------------------------------------------- livro
async def processar(arquivo, simular):
    nome = os.path.basename(arquivo)
    slug = slugify(os.path.splitext(nome)[0])
    pasta = os.path.join(BIB, slug)
    os.makedirs(pasta, exist_ok=True)
    print(f"▶ {nome} → {slug}", flush=True)

    titulo, autor, caps = extrair(arquivo, CFG["max_palavras_por_faixa"], CFG.get("palavras_primeira_faixa", 150))
    if not caps:
        raise RuntimeError("não encontrei texto (PDF escaneado? precisa de OCR)")
    with open(os.path.join(pasta, "texto.json"), "w", encoding="utf-8") as f:
        json.dump({"titulo": titulo or os.path.splitext(nome)[0], "autor": autor, "capitulos": caps},
                  f, ensure_ascii=False, separators=(",", ":"))

    idx = ler_indice()
    livro = entrada_do_livro(idx, slug)
    # se o texto mudou (livro reenviado), recomeça
    if livro.get("capitulos") != len(caps) or livro.get("arquivo") != nome:
        livro["duracoes"] = [None] * len(caps)
    livro.update({"titulo": titulo or os.path.splitext(nome)[0], "autor": autor, "arquivo": nome,
                  "capitulos": len(caps), "status": "narrando", "erro": None})
    livro.setdefault("duracoes", [None] * len(caps))
    livro["prontos"] = sum(d is not None for d in livro["duracoes"])
    salvar_indice(idx)
    publicar(f"Narrando: {livro['titulo']}")

    faltam = [i for i, d in enumerate(livro["duracoes"]) if d is None]
    sem = asyncio.Semaphore(CFG["capitulos_em_paralelo"])

    async def tarefa(i):
        async with sem:
            return await narrar_capitulo(pasta, i, caps[i], simular)

    ultimo = time.time()
    # create_task na ordem do livro: com o semáforo (FIFO) o começo é narrado primeiro
    tarefas = [asyncio.create_task(tarefa(i)) for i in faltam]
    for fut in asyncio.as_completed(tarefas):
        i, dur = await fut
        livro["duracoes"][i] = dur
        livro["prontos"] = sum(d is not None for d in livro["duracoes"])
        print(f"  ✓ {livro['prontos']}/{len(caps)}  {caps[i]['titulo'][:50]}", flush=True)
        salvar_indice(idx)
        primeira_pronta = livro["duracoes"][0] is not None and not livro.get("_pub0")
        if primeira_pronta or time.time() - ultimo > INTERVALO_COMMIT:
            livro["_pub0"] = True
            publicar(f"{livro['titulo']}: {livro['prontos']}/{len(caps)}")
            ultimo = time.time()

    livro["status"] = "pronto"
    salvar_indice(idx)
    os.replace(arquivo, os.path.join(pasta, "original" + os.path.splitext(nome)[1].lower()))
    publicar(f"Pronto: {livro['titulo']}")


def apagar(slug):
    idx = ler_indice()
    idx["livros"] = [l for l in idx["livros"] if l["slug"] != slug]
    salvar_indice(idx)
    git("rm", "-r", "-q", "--cached", "--sparse", "--ignore-unmatch", f"biblioteca/{slug}", check=False)
    for f in os.listdir(ENTRADA):  # tira também o original da fila, senão ele é narrado de novo
        if not f.startswith(".") and slugify(os.path.splitext(f)[0]) == slug:
            os.remove(os.path.join(ENTRADA, f))
    subprocess.run(["rm", "-rf", os.path.join(BIB, slug)])
    publicar(f"Apagado: {slug}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apagar")
    ap.add_argument("--simular", action="store_true")
    a = ap.parse_args()
    if NO_ACTIONS:
        git("config", "user.name", "narrador")
        git("config", "user.email", "narrador@users.noreply.github.com")
    if a.apagar:
        apagar(a.apagar.strip())
        return
    arquivos = sorted(os.path.join(ENTRADA, f) for f in os.listdir(ENTRADA) if not f.startswith("."))
    falhou = False
    for arq in arquivos:
        try:
            await processar(arq, a.simular)
        except Exception as e:  # noqa: BLE001
            falhou = True
            print(f"✗ {arq}: {e}", flush=True)
            idx = ler_indice()
            livro = entrada_do_livro(idx, slugify(os.path.splitext(os.path.basename(arq))[0]))
            livro.update({"status": "erro", "erro": str(e)[:300]})
            livro.setdefault("titulo", os.path.basename(arq))
            salvar_indice(idx)
            publicar(f"Erro: {os.path.basename(arq)}")
    sys.exit(1 if falhou else 0)


if __name__ == "__main__":
    asyncio.run(main())
