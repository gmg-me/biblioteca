"""Extrai título, autor e capítulos (lista de parágrafos) de EPUB, PDF, DOCX, TXT, MD e HTML.
Outros formatos (MOBI, AZW3, FB2, RTF, ODT...) são convertidos para EPUB via Calibre antes."""
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter

BLOCOS = ["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "dd", "dt", "figcaption", "td"]
NATIVOS = {".epub", ".pdf", ".docx", ".txt", ".md", ".markdown", ".html", ".htm", ".xhtml", ".rtf"}


def limpar(t):
    t = t.replace("­", "").replace(" ", " ")
    return re.sub(r"\s+", " ", t).strip()


# partes que não são o livro em si: não são narradas
PULAR = re.compile(
    r"^\W*(capa|cover|contra[- ]?capa|orelhas?|ficha|cataloga|cr[ée]ditos|copyright|dados de copyright|"
    r"direitos|sum[áa]rio|[íi]ndice|contents|table of contents|title ?page|folha de rosto|p[áa]gina de rosto|"
    r"outras obras|do mesmo autor|also by|about the publisher|sobre a obra|sobre a editora|le ?livros|"
    r"ebook|e-book|isbn)\b", re.I)


def eh_extra(cap):
    """Capa, contracapa, orelhas, ficha, sumário, aviso de copyright etc."""
    if cap.get("_pre") and palavras(cap["paras"]) < 600:
        return True  # texto antes do 1º item do sumário (folha de rosto, aviso de copyright)
    if PULAR.match(cap.get("titulo") or "") or (cap["paras"] and PULAR.match(cap["paras"][0])):
        return True
    ps = cap["paras"]
    if len(ps) >= 5 and sum(bool(re.search(r"(\.{3,}|\s)\d{1,4}$", p)) for p in ps) > 0.5 * len(ps):
        return True  # parece um sumário (linhas terminando em nº de página)
    return False


def palavras(paras):
    return sum(len(p.split()) for p in paras)


# ---------------------------------------------------------------- HTML / EPUB
def paragrafos_html(html):
    from bs4 import BeautifulSoup

    import warnings
    from bs4 import XMLParsedAsHTMLWarning

    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer", "sup", "rt", "rp"]):
        if tag.name in ("sup",) and not tag.get_text(strip=True).isdigit():
            continue
        tag.decompose()
    body = soup.body or soup
    out = []
    for el in body.find_all(BLOCOS + ["div"]):
        if el.find(BLOCOS + ["div"]):
            continue  # só blocos "folha"
        t = limpar(el.get_text(" "))
        if t:
            out.append((el.name, t))
    if not out:
        t = limpar(body.get_text(" "))
        if t:
            out.append(("p", t))
    return out


def ler_epub(caminho):
    import ebooklib
    from ebooklib import epub

    livro = epub.read_epub(caminho, {"ignore_ncx": False})

    def meta(campo):
        v = livro.get_metadata("DC", campo)
        return limpar(v[0][0]) if v else ""

    titulos = {}

    def varrer(itens):
        for it in itens:
            if isinstance(it, tuple):
                sec, filhos = it
                if getattr(sec, "href", None):
                    titulos.setdefault(sec.href.split("#")[0], sec.title)
                varrer(filhos)
            elif getattr(it, "href", None):
                titulos.setdefault(it.href.split("#")[0], it.title)

    varrer(livro.toc)

    caps = []
    for idref, _ in livro.spine:
        item = livro.get_item_with_id(idref)
        if not item or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        blocos = paragrafos_html(item.get_content())
        paras = [t for _, t in blocos]
        if palavras(paras) < 15:
            continue  # capa, página em branco
        titulo = titulos.get(item.get_name()) or next((t for n, t in blocos if n in ("h1", "h2", "h3")), "")
        if titulo and paras and limpar(paras[0]).lower() == limpar(titulo).lower():
            paras = paras[1:]
        caps.append({"titulo": limpar(titulo), "paras": paras})
    return meta("title"), meta("creator"), juntar_pequenos(caps)


def ler_html(caminho):
    with open(caminho, "rb") as f:
        blocos = paragrafos_html(f.read())
    return "", "", por_titulos(blocos, ("h1", "h2"))


def por_titulos(blocos, niveis):
    caps, atual = [], {"titulo": "", "paras": []}
    for nome, t in blocos:
        if nome in niveis:
            if atual["paras"]:
                caps.append(atual)
            atual = {"titulo": t, "paras": []}
        else:
            atual["paras"].append(t)
    if atual["paras"]:
        caps.append(atual)
    return juntar_pequenos(caps)


# ---------------------------------------------------------------- PDF
def ler_pdf(caminho):
    import pymupdf as fitz

    doc = fitz.open(caminho)
    norm = lambda s: re.sub(r"\d+", "#", limpar(s).lower())
    paginas = []
    for pg in doc:
        blocos = [b for b in pg.get_text("blocks", sort=True) if b[6] == 0 and limpar(b[4])]
        paginas.append(blocos)

    # cabeçalhos/rodapés: linhas do topo/base da página que se repetem em muitas páginas
    def linhas(bl):
        return [ln for b in bl for ln in b[4].split("\n") if limpar(ln)]

    cont = Counter()
    for bl in paginas:
        ls = linhas(bl)
        for ln in set(ls[:2] + ls[-2:]):
            cont[norm(ln)] += 1
    repetidos = {k for k, v in cont.items() if len(paginas) > 4 and v >= max(3, 0.3 * len(paginas))}

    inicio_pag, paras = [], []
    for bl in paginas:
        inicio_pag.append(len(paras))
        for b in bl:
            txt = "\n".join(ln for ln in b[4].split("\n") if norm(ln) not in repetidos)
            if re.fullmatch(r"\s*[\divxlcIVXLC\-–— ]{0,8}\s*", txt):
                continue  # vazio ou número de página
            txt = re.sub(r"(\w)-\n(\w)", r"\1\2", txt)  # des-hifenizar
            txt = limpar(txt)
            if not txt:
                continue
            # parágrafo quebrado entre blocos/páginas
            if paras and not re.search(r"[.!?:;\"”»)]$", paras[-1]) and re.match(r"[a-zà-ÿ(,]", txt):
                paras[-1] += " " + txt
            else:
                paras.append(txt)
    inicio_pag.append(len(paras))

    toc = [t for t in doc.get_toc() if t[0] <= 2]
    caps = []
    if len(toc) >= 2:
        marcas = sorted({(inicio_pag[max(0, min(p - 1, len(paginas) - 1))], limpar(t)) for _, t, p in toc if p > 0})
        if marcas and marcas[0][0] > 0:
            marcas.insert(0, (0, "\0pre"))
        for i, (ini, tit) in enumerate(marcas):
            fim = marcas[i + 1][0] if i + 1 < len(marcas) else len(paras)
            ps = paras[ini:fim]
            junto = lambda x: re.sub(r"\W+", "", x).lower()
            while ps and tit and junto(ps[0]) and junto(ps[0]) in junto(tit) + junto(tit):
                ps = ps[1:]  # tira o título repetido no texto
            if ps:
                pre = tit == "\0pre"
                caps.append({"titulo": "" if pre else tit, "paras": ps, "_pre": pre})
    else:
        caps = [{"titulo": "", "paras": paras}]
    meta = doc.metadata or {}
    return limpar(meta.get("title", "")), limpar(meta.get("author", "")), juntar_pequenos(caps)


# ---------------------------------------------------------------- DOCX / TXT
def ler_docx(caminho):
    import docx

    d = docx.Document(caminho)
    blocos = []
    for p in d.paragraphs:
        t = limpar(p.text)
        if not t:
            continue
        estilo = (p.style.name or "").lower()
        nivel = "h1" if re.search(r"(heading|título|titulo) ?1$", estilo) or estilo == "title" else "p"
        blocos.append((nivel, t))
    cp = d.core_properties
    return limpar(cp.title or ""), limpar(cp.author or ""), por_titulos(blocos, ("h1",))


def ler_txt(caminho):
    raw = open(caminho, "rb").read()
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            texto = raw.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    blocos = []
    for bloco in re.split(r"\n\s*\n", texto.replace("\r", "")):
        b = bloco.strip()
        if not b:
            continue
        m = re.match(r"^#{1,2}\s+(.+)$", b)
        if m and "\n" not in b:
            blocos.append(("h1", limpar(m.group(1))))
        elif re.match(r"^(cap[ií]tulo|chapter|parte|part)\b.{0,60}$", b, re.I):
            blocos.append(("h1", limpar(b)))
        else:
            blocos.append(("p", limpar(re.sub(r"^#+\s*", "", b))))
    return "", "", por_titulos(blocos, ("h1",))


def ler_rtf(caminho):
    """RTF direto em Python (sem instalar o Calibre, que leva ~2 min no runner)."""
    from striprtf.striprtf import rtf_to_text

    raw = open(caminho, "rb").read().decode("latin-1")
    texto = rtf_to_text(raw, errors="ignore")
    tmp = os.path.join(tempfile.mkdtemp(), "t.txt")
    open(tmp, "w", encoding="utf-8").write(re.sub(r"\n(?=\S)", "\n\n", texto))
    return ler_txt(tmp)


# ---------------------------------------------------------------- utilidades
def juntar_pequenos(caps, minimo=120):
    """Remove capa/sumário etc. e junta capítulos minúsculos (epígrafe, título de parte) ao seguinte."""
    caps = [c for c in caps if not eh_extra(c)] or caps
    out, pendente = [], None
    for c in caps:
        if pendente:
            c = {"titulo": c["titulo"] or pendente["titulo"], "paras": pendente["paras"] + c["paras"], "_pre": c.get("_pre")}
            pendente = None
        if palavras(c["paras"]) < minimo:
            pendente = c
        else:
            out.append(c)
    if pendente:
        if out:
            out[-1]["paras"] += pendente["paras"]
        else:
            out.append(pendente)
    return out


def fatiar(caps, maximo, primeira=None):
    """Divide o livro em faixas de áudio. Com `primeira`, as faixas iniciais crescem em dobro
    (150 → 300 → 600 → 1200 → 2400 → `maximo` palavras): o começo fica pronto em segundos e,
    como a narração roda em paralelo, cada faixa fica pronta antes de você chegar nela."""
    out, acumulado = [], 0
    for c in caps:
        partes, atual, n = [], [], 0
        for p in c["paras"]:
            limite = min(maximo, max(primeira, acumulado)) if primeira else maximo
            atual.append(p)
            n += len(p.split())
            if n >= limite:
                partes.append(atual)
                acumulado += n
                atual, n = [], 0
        if atual:
            limite = min(maximo, max(primeira, acumulado)) if primeira else maximo
            if partes and n < limite * 0.3:
                partes[-1] += atual
            else:
                partes.append(atual)
            acumulado += n
        for i, ps in enumerate(partes, 1):
            out.append({"titulo": c["titulo"] or "Parte", "parte": i, "paras": ps})
    return out


def converter_para_epub(caminho):
    if not shutil.which("ebook-convert"):
        subprocess.run("sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq calibre",
                       shell=True, check=True)
    destino = os.path.join(tempfile.mkdtemp(), "convertido.epub")
    subprocess.run(["ebook-convert", caminho, destino], check=True, stdout=subprocess.DEVNULL)
    return destino


def extrair(caminho, max_palavras=3000, primeira=150):
    ext = os.path.splitext(caminho)[1].lower()
    if ext not in NATIVOS:
        caminho, ext = converter_para_epub(caminho), ".epub"
    leitor = {".epub": ler_epub, ".pdf": ler_pdf, ".docx": ler_docx, ".txt": ler_txt, ".md": ler_txt,
              ".markdown": ler_txt, ".rtf": ler_rtf, ".html": ler_html, ".htm": ler_html, ".xhtml": ler_html}[ext]
    titulo, autor, caps = leitor(caminho)
    caps = [c for c in caps if c["paras"] and not eh_extra(c)] or [c for c in caps if c["paras"]]
    for c in caps:
        c.pop("_pre", None)
    for i, c in enumerate(caps, 1):
        c["titulo"] = c["titulo"] or f"Parte {i}"
    return titulo, autor, fatiar(caps, max_palavras, primeira)
