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


# ---------------------------------------------------------------- idioma do livro
PALAVRAS = {
    "pt": "de a o que e do da em um para é com não uma os no se na por mais as dos como mas foi ao ele das tem à seu sua ou ser quando muito há nos já está eu também só pelo pela até isso ela entre era depois sem mesmo aos ter seus quem nas me esse eles estão você tinha foram essa num nem suas meu às minha têm numa pelos elas havia seja qual será nós tenho lhe deles essas esses pelas este fosse dele são então".split(),
    "en": "the of and to in is that it for was on are as with his they be at one have this from or had by not but what some we can out other were all there when up use your how said an each she which do their time if will way about many then them would write like so these her long make thing see him two has look more day could go come did my sound no most number who over know than call first people may down side been now find".split(),
    "es": "de la que el en y a los se del las un por con no una su para es al lo como más pero sus le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos durante todos uno les ni contra otros ese eso ante ellos e esto mí antes algunos qué unos yo otro otras otra él tanto esa estos mucho quienes nada muchos cual poco ella estar estas algunas algo nosotros".split(),
    "fr": "de la le et les des en un du une que est pour qui dans par plus pas au sur ne se ce il sont avec ou mais comme on tout nous sa son leurs aux elle été cette fait être".split(),
    "it": "di e il la che in a per un è non una del le si i con da al dei della sono gli lo ma come anche più ha nel alla questo essere ci era".split(),
    "de": "der die und in den von zu das mit sich des auf für ist im dem nicht ein eine als auch es an werden aus er hat dass sie nach wird bei einer um am sind noch wie".split(),
}


def idioma_do_livro(caps):
    """Idioma predominante do texto inteiro (contagem de palavras funcionais)."""
    cont = {k: 0 for k in PALAVRAS}
    sets = {k: set(v) for k, v in PALAVRAS.items()}
    for c in caps:
        for p in c["paras"]:
            for w in re.findall(r"[a-zà-ÿ]+", p.lower()):
                for k, st in sets.items():
                    if w in st:
                        cont[k] += 1
    # palavras comuns a pt/es ("de", "a", "que"...) contam para os dois; as exclusivas desempatam
    return max(cont, key=cont.get)


def vozes_para(idioma):
    v = CFG.get("vozes", {})
    lista = v.get(idioma) or v.get("*") or [CFG.get("voz", "pt-BR-ThalitaMultilingualNeural")]
    return [lista] if isinstance(lista, str) else lista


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


async def sintetizar(texto, mp3, simular=False, voz=None):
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

    com = edge_tts.Communicate(texto, voz, rate=CFG["velocidade"], pitch=CFG["tom"],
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


async def narrar_capitulo(pasta, n, cap, simular, vozes):
    blocos = [cap["titulo"]] + cap["paras"]
    # o título só é narrado na 1ª faixa do capítulo
    texto = (cap["titulo"] + ".\n\n" if cap.get("parte", 1) == 1 else "") + "\n\n".join(cap["paras"])
    mp3 = os.path.join(pasta, f"cap-{n:03d}.mp3")
    for tentativa in range(6):
        try:
            # 1ª voz da lista; se ela falhar 3 vezes seguidas, passa para a próxima (reserva)
            frases, dur = await sintetizar(texto, mp3, simular, vozes[min(tentativa // 3, len(vozes) - 1)])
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
        livro["versao"] = int(time.time())  # o app usa isso para não tocar áudio antigo do cache
    idioma = idioma_do_livro(caps)
    vozes = vozes_para(idioma)
    print(f"  idioma: {idioma} → voz: {vozes[0]}", flush=True)
    livro.update({"titulo": titulo or os.path.splitext(nome)[0], "autor": autor, "arquivo": nome, "idioma": idioma,
                  "capitulos": len(caps), "status": "narrando", "erro": None})
    livro.setdefault("duracoes", [None] * len(caps))
    livro["prontos"] = sum(d is not None for d in livro["duracoes"])
    salvar_indice(idx)
    publicar(f"Narrando: {livro['titulo']}")

    faltam = [i for i, d in enumerate(livro["duracoes"]) if d is None]
    sem = asyncio.Semaphore(CFG["capitulos_em_paralelo"])

    async def tarefa(i):
        async with sem:
            return await narrar_capitulo(pasta, i, caps[i], simular, vozes)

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


def renarrar(slug):
    """Põe o arquivo original de volta na fila e apaga a narração antiga."""
    livro = next((l for l in ler_indice()["livros"] if l["slug"] == slug), None)
    if not livro or not livro.get("arquivo"):
        raise SystemExit(f"livro não encontrado: {slug}")
    ext = os.path.splitext(livro["arquivo"])[1].lower()
    conteudo = subprocess.run(["git", "show", f"HEAD:biblioteca/{slug}/original{ext}"], cwd=RAIZ,
                              capture_output=True, check=True).stdout
    apagar(slug)
    with open(os.path.join(ENTRADA, livro["arquivo"]), "wb") as f:
        f.write(conteudo)
    publicar(f"Narrar de novo: {livro['titulo']}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apagar")
    ap.add_argument("--renarrar")
    ap.add_argument("--simular", action="store_true")
    a = ap.parse_args()
    if NO_ACTIONS:
        git("config", "user.name", "narrador")
        git("config", "user.email", "narrador@users.noreply.github.com")
    if a.apagar:
        apagar(a.apagar.strip())
        return
    if a.renarrar:
        renarrar(a.renarrar.strip())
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
