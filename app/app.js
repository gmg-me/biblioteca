/* Leitor — PWA que lê livros narrados pela Thalita Multilingual guardados num repositório privado do GitHub. */
"use strict";

const $ = (s) => document.querySelector(s);
const LS = {
  get: (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const CACHE_DADOS = "leitor-dados-v1";
const CACHE_AUDIO = "leitor-audio-v1";
const VELOCIDADES = [0.8, 1, 1.15, 1.3, 1.5, 1.75, 2];

let cfg = LS.get("cfg", null);
let indice = LS.get("indice", { livros: [] });

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
if (navigator.storage && navigator.storage.persist) navigator.storage.persist();

/* ------------------------------------------------------------------ GitHub API */
const API = () => `https://api.github.com/repos/${cfg.owner}/${cfg.repo}`;
const caminho = (p) => p.split("/").map(encodeURIComponent).join("/");

async function gh(url, opts = {}) {
  const r = await fetch(url.startsWith("http") ? url : API() + url, {
    cache: "no-store",
    ...opts,
    headers: {
      Authorization: `Bearer ${cfg.token}`,
      "X-GitHub-Api-Version": "2022-11-28",
      Accept: "application/vnd.github+json",
      ...(opts.headers || {}),
    },
  });
  if (!r.ok && r.status !== 404) throw new Error(`GitHub ${r.status}: ${(await r.text()).slice(0, 140)}`);
  return r;
}
const bruto = (p) => gh(`/contents/${caminho(p)}?ref=main`, { headers: { Accept: "application/vnd.github.raw+json" } });

const chaveCache = (p) => {
  // livro narrado de novo → nova "versao" → não reaproveita áudio/tempos antigos do cache
  const l = indice.livros.find((x) => p.startsWith(`biblioteca/${x.slug}/`));
  return new URL(`__dados/${cfg.repo}/${p}${l && l.versao ? "?v=" + l.versao : ""}`, location.href).href;
};

/** JSON do repositório. imutavel=true: usa cache se houver; senão rede primeiro, cache se offline. */
async function lerJSON(p, imutavel = false) {
  const cache = await caches.open(CACHE_DADOS);
  const k = chaveCache(p);
  if (imutavel) { const c = await cache.match(k); if (c) return c.json(); }
  try {
    const r = await bruto(p);
    if (r.status === 404) return null;
    const txt = await r.text();
    await cache.put(k, new Response(txt, { headers: { "Content-Type": "application/json" } }));
    return JSON.parse(txt);
  } catch (e) {
    const c = await cache.match(k);
    if (c) return c.json();
    throw e;
  }
}

async function audioBlob(slug, c) {
  const cache = await caches.open(CACHE_AUDIO);
  const k = chaveCache(`biblioteca/${slug}/cap-${String(c).padStart(3, "0")}.mp3`);
  const hit = await cache.match(k);
  if (hit) return hit.blob();
  const r = await bruto(`biblioteca/${slug}/cap-${String(c).padStart(3, "0")}.mp3`);
  if (r.status === 404) throw new Error("áudio ainda não disponível");
  const blob = new Blob([await r.arrayBuffer()], { type: "audio/mpeg" });
  await cache.put(k, new Response(blob, { headers: { "Content-Type": "audio/mpeg" } }));
  return blob;
}

async function apagarCaches(slug) {
  for (const nome of [CACHE_DADOS, CACHE_AUDIO]) {
    const cache = await caches.open(nome);
    for (const req of await cache.keys()) if (req.url.includes(`/biblioteca/${slug}/`)) await cache.delete(req);
  }
  localStorage.removeItem("pos:" + slug);
}

/* ------------------------------------------------------------------ rotas */
function mostrar(id) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== id));
}
function rota() {
  const h = location.hash;
  if (!cfg) return telaConfig();
  if (h.startsWith("#/ler/")) return abrirLivro(decodeURIComponent(h.slice(6)));
  if (h === "#/config") return telaConfig();
  fecharLivro();
  telaBiblioteca();
}
window.addEventListener("hashchange", rota);

/* ------------------------------------------------------------------ configuração */
function telaConfig() {
  mostrar("v-config");
  $("#c-owner").value = cfg?.owner || "";
  $("#c-repo").value = cfg?.repo || "";
  $("#c-token").value = cfg?.token || "";
}
$("#c-salvar").onclick = async () => {
  const novo = { owner: $("#c-owner").value.trim(), repo: $("#c-repo").value.trim(), token: $("#c-token").value.trim() };
  $("#c-msg").textContent = "Testando…";
  const antigo = cfg;
  cfg = novo;
  try {
    const r = await gh("");
    if (r.status === 404) throw new Error("repositório não encontrado (ou token sem acesso a ele)");
    LS.set("cfg", cfg);
    location.hash = "#/";
    rota();
  } catch (e) {
    cfg = antigo;
    $("#c-msg").textContent = e.message;
  }
};

/* ------------------------------------------------------------------ biblioteca */
let pollBib = null;
let enviados = LS.get("enviados", []); // uploads que ainda não apareceram no índice
const slugify = (n) => n.normalize("NFKD").replace(/[^\x00-\x7f]/g, "").toLowerCase()
  .replace(/\.[^.]+$/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "livro";

async function telaBiblioteca() {
  mostrar("v-bib");
  desenharLista();
  try {
    indice = (await lerJSON("biblioteca.json")) || { livros: [] };
    LS.set("indice", indice);
    desenharLista();
  } catch (e) {
    aviso(navigator.onLine ? e.message : "Offline — mostrando o que já foi baixado.");
  }
  enviados = enviados.filter((e) => !indice.livros.some((l) => l.slug === e.slug) && Date.now() - e.t < 15 * 60e3);
  LS.set("enviados", enviados);
  desenharLista();
  clearTimeout(pollBib);
  if ((enviados.length || indice.livros.some((l) => l.status === "narrando")) && !$("#v-bib").hidden)
    pollBib = setTimeout(telaBiblioteca, 8000);
}

function aviso(t) { const a = $("#b-aviso"); a.hidden = !t; a.textContent = t || ""; }

function desenharLista() {
  const ul = $("#b-lista");
  ul.innerHTML = "";
  const lista = [...enviados.map((e) => ({ slug: e.slug, titulo: e.nome, status: "fila" })), ...indice.livros];
  $("#b-vazio").hidden = lista.length > 0;
  for (const l of lista) {
    const li = document.createElement("li");
    const t = document.createElement("div");
    t.className = "t";
    t.textContent = l.titulo || l.slug;
    let s = "";
    if (l.status === "fila") s = "na fila… (~1 min)";
    else if (l.status === "narrando") s = l.prontos ? `ouvir já · narrando ${l.prontos}/${l.capitulos}` : "preparando o primeiro trecho…";
    else if (l.status === "erro") s = `erro: ${l.erro || ""}`;
    if (s) { const sp = document.createElement("span"); sp.className = "s"; sp.textContent = s; t.append(sp); }
    t.onclick = () => (location.hash = "#/ler/" + encodeURIComponent(l.slug));
    const x = document.createElement("button");
    x.className = "x";
    x.textContent = "Apagar";
    x.onclick = () => apagarLivro(l);
    li.append(t, x);
    ul.append(li);
  }
}

$("#b-editar").onclick = () => {
  const ul = $("#b-lista");
  ul.classList.toggle("editando");
  $("#b-editar").textContent = ul.classList.contains("editando") ? "OK" : "Editar";
};
$("#b-config").onclick = () => (location.hash = "#/config");

async function apagarLivro(l) {
  if (!confirm(`Apagar “${l.titulo}” do repositório?`)) return;
  try {
    // a narração em andamento bloquearia a exclusão (mesma fila): cancela; o resto retoma depois
    for (const st of ["in_progress", "queued"]) {
      const r = await (await gh(`/actions/workflows/narrar.yml/runs?status=${st}&per_page=20`)).json();
      for (const run of r.workflow_runs || []) await gh(`/actions/runs/${run.id}/cancel`, { method: "POST" });
    }
    await gh("/actions/workflows/narrar.yml/dispatches", {
      method: "POST",
      body: JSON.stringify({ ref: "main", inputs: { apagar: l.slug } }),
    });
    indice.livros = indice.livros.filter((x) => x.slug !== l.slug);
    LS.set("indice", indice);
    await apagarCaches(l.slug);
    desenharLista();
    aviso("Apagando no GitHub (leva ~1 min).");
  } catch (e) { aviso(e.message); }
}

$("#b-arquivo").onchange = async (ev) => {
  const f = ev.target.files[0];
  ev.target.value = "";
  if (!f) return;
  aviso(`Enviando “${f.name}”…`);
  try {
    const b64 = await new Promise((ok, erro) => {
      const fr = new FileReader();
      fr.onload = () => ok(String(fr.result).split(",")[1]);
      fr.onerror = erro;
      fr.readAsDataURL(f);
    });
    const p = `/contents/entrada/${caminho(f.name)}`;
    const existente = await gh(p + "?ref=main");
    const sha = existente.ok ? (await existente.json()).sha : undefined;
    await gh(p, { method: "PUT", body: JSON.stringify({ message: `Adicionar ${f.name}`, content: b64, branch: "main", sha }) });
    aviso("");
    enviados.unshift({ slug: slugify(f.name), nome: f.name.replace(/\.[^.]+$/, ""), t: Date.now() });
    LS.set("enviados", enviados);
    telaBiblioteca();
  } catch (e) { aviso(e.message); }
};

/* ------------------------------------------------------------------ leitor */
const audio = $("#audio");
let L = null; // estado do livro aberto
let ultimoToqueUsuario = 0;
let seguir = LS.get("seguir", true);
let fonte = LS.get("fonte", 19);
document.documentElement.style.setProperty("--fonte", fonte + "px");

let pollLer = null;
let querTocar = false; // apertou ▶ antes de existir áudio

async function abrirLivro(slug) {
  clearTimeout(pollBib);
  clearTimeout(pollLer);
  mostrar("v-ler");
  if (L && L.slug === slug) return;
  fecharLivro();
  const meta = indice.livros.find((l) => l.slug === slug) || { slug, duracoes: [] };
  const art = $("#l-texto");
  art.innerHTML = '<p class="nota">Carregando…</p>';
  let livro;
  try { livro = await lerJSON(`biblioteca/${slug}/texto.json`); }
  catch (e) { art.innerHTML = `<p class="nota">${e.message}</p>`; return; }
  if (!livro) {
    art.innerHTML = '<p class="nota">Preparando o livro… abre sozinho em instantes.</p>';
    pollLer = setTimeout(() => location.hash === "#/ler/" + encodeURIComponent(slug) && abrirLivro(slug), 6000);
    return;
  }

  L = { slug, livro, meta, tempos: {}, cap: -1, segAtivos: [], url: null, carregando: null };
  document.title = livro.titulo;
  art.innerHTML = "";
  livro.capitulos.forEach((cap, c) => art.append(secao(cap, c)));
  observarSecoes();
  $("#l-seguir").textContent = `Seguir narração: ${seguir ? "sim" : "não"}`;
  audio.playbackRate = LS.get("vel", 1);
  $("#p-vel").textContent = fmtVel(audio.playbackRate);

  let pos = LS.get("pos:" + slug, null);
  if (!pos || (pos.n != null && pos.n !== livro.capitulos.length) || pos.c >= livro.capitulos.length)
    LS.set("pos:" + slug, (pos = { c: 0, t: 0, y: 0, n: livro.capitulos.length }));
  window.scrollTo(0, pos.y || 0);
  if (temAudio(pos.c)) {
    await carregarCap(pos.c, pos.t || 0, false);
    const segs = L?.tempos[pos.c]?.segs;
    if (segs && pos.t > 0) { atualizarDestaque(true); }
  } else {
    $("#p-cap").textContent = livro.capitulos[pos.c]?.titulo || "";
  }
  atualizarProgresso();
  if (meta.status !== "pronto") vigiarNarracao();
}

async function vigiarNarracao() {
  clearTimeout(pollLer);
  if (!L) return;
  const slug = L.slug;
  try {
    indice = (await lerJSON("biblioteca.json")) || indice;
    LS.set("indice", indice);
  } catch {}
  if (!L || L.slug !== slug) return;
  const meta = indice.livros.find((l) => l.slug === slug);
  if (meta) {
    L.meta = meta;
    document.querySelectorAll("#l-texto section.sem-audio").forEach((s) => {
      if (temAudio(+s.dataset.c)) s.classList.remove("sem-audio");
    });
    if (L.cap >= 0) prepararProxima(L.cap + 1);
    if (querTocar && L.cap < 0) {
      const pos = LS.get("pos:" + slug, { c: 0, t: 0 });
      if (temAudio(pos.c)) { querTocar = false; carregarCap(pos.c, pos.t || 0, true); }
    }
    if (meta.status === "pronto" && !querTocar) return;
  }
  pollLer = setTimeout(vigiarNarracao, 8000);
}

/** iOS só deixa tocar depois de um toque: "destrava" o <audio> com silêncio dentro do gesto */
function destravarAudio() {
  if (audio.dataset.destravado) return;
  audio.dataset.destravado = 1;
  if (!audio.src) {
    audio.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
    audio.play().then(() => audio.pause()).catch(() => {});
  }
}

function fecharLivro() {
  clearTimeout(pollLer);
  querTocar = false;
  if (!L) return;
  salvarPos();
  audio.pause();
  if (L.url) URL.revokeObjectURL(L.url);
  if (L.prox) URL.revokeObjectURL(L.prox.url);
  audio.removeAttribute("src");
  L = null;
  $("#l-painel").hidden = true;
  document.title = "Leitor";
}

const temAudio = (c) => L && L.meta.duracoes && L.meta.duracoes[c] != null;

function secao(cap, c) {
  const s = document.createElement("section");
  s.dataset.c = c;
  if (!temAudio(c)) s.classList.add("sem-audio");
  const h = document.createElement("h2");
  h.textContent = cap.titulo;
  if ((cap.parte || 1) > 1) { h.hidden = true; s.classList.add("cont"); } // continuação: sem título
  s.append(h);
  for (const p of cap.paras) { const el = document.createElement("p"); el.textContent = p; s.append(el); }
  return s;
}

/** Quebra os blocos da seção em <span class="f"> por frase, usando cap-NNN.json */
function aplicarTempos(c) {
  const sec = $(`#l-texto section[data-c="${c}"]`);
  const t = L.tempos[c];
  if (!sec || !t || sec.dataset.ok) return;
  sec.dataset.ok = 1;
  const cap = L.livro.capitulos[c];
  const porBloco = new Map();
  t.segs.forEach((s, k) => { if (!porBloco.has(s[0])) porBloco.set(s[0], []); porBloco.get(s[0]).push([s, k]); });
  const els = sec.children; // [h2, p0, p1, ...]
  for (const [p, lista] of porBloco) {
    const el = els[p + 1];
    const texto = p < 0 ? cap.titulo : cap.paras[p];
    if (!el || texto == null) continue;
    const frag = document.createDocumentFragment();
    let cur = 0;
    for (const [s, k] of lista) {
      if (s[1] > cur) frag.append(texto.slice(cur, s[1]));
      const sp = document.createElement("span");
      sp.className = "f";
      sp.dataset.k = k;
      sp.textContent = texto.slice(s[1], s[2]);
      frag.append(sp);
      cur = s[2];
    }
    if (cur < texto.length) frag.append(texto.slice(cur));
    el.textContent = "";
    el.append(frag);
  }
}

async function carregarTempos(c) {
  if (!L || L.tempos[c] || !temAudio(c)) return L?.tempos[c];
  const slug = L.slug;
  const t = await lerJSON(`biblioteca/${slug}/cap-${String(c).padStart(3, "0")}.json`, true);
  if (!L || L.slug !== slug || !t) return null;
  L.tempos[c] = t;
  aplicarTempos(c);
  return t;
}

let obs = null;
function observarSecoes() {
  obs?.disconnect();
  obs = new IntersectionObserver((ents) => {
    for (const e of ents) if (e.isIntersecting) carregarTempos(+e.target.dataset.c).catch(() => {});
  }, { rootMargin: "600px 0px" });
  document.querySelectorAll("#l-texto section").forEach((s) => obs.observe(s));
}

async function carregarCap(c, t = 0, tocar = true) {
  if (!L || !temAudio(c)) return false;
  const slug = L.slug;
  const pedido = (L.carregando = Symbol());
  // caminho rápido (troca de faixa): a próxima já está pronta na memória → troca sem esperar nada
  const pronta = L.prox && L.prox.c === c && L.prox.slug === slug ? L.prox : null;
  if (!pronta) $("#p-cap").textContent = `${L.livro.capitulos[c].titulo} · carregando…`;
  try {
    let url;
    if (pronta) { url = pronta.url; L.prox = null; }
    else {
      const [blob] = await Promise.all([audioBlob(slug, c), carregarTempos(c)]);
      if (!L || L.carregando !== pedido) return false;
      url = URL.createObjectURL(blob);
    }
    if (L.url && L.url !== url) URL.revokeObjectURL(L.url);
    L.url = url;
    L.cap = c;
    L.segAtivos = [];
    audio.src = url;
    audio.playbackRate = LS.get("vel", 1);
    if (tocar && t < 0.1) audio.play().catch(() => {}); // toca já; o resto acontece em paralelo
    if (t >= 0.1) {
      await new Promise((ok) => audio.addEventListener("loadedmetadata", ok, { once: true }));
      audio.currentTime = Math.min(t, (audio.duration || 1e9) - 0.5);
      if (tocar) await audio.play().catch(() => {});
    }
    $("#p-cap").textContent = L.livro.capitulos[c].titulo;
    carregarTempos(c).catch(() => {});
    salvarPos();
    sessaoMidia();
    prepararProxima(c + 1);
    return true;
  } catch (e) {
    $("#p-cap").textContent = e.message;
    return false;
  }
}

/** Deixa a próxima faixa decodificável na memória (blob + URL) para a troca ser instantânea. */
async function prepararProxima(c) {
  if (!L || !temAudio(c) || (L.prox && L.prox.c === c)) return;
  const slug = L.slug;
  try {
    const [blob] = await Promise.all([audioBlob(slug, c), carregarTempos(c)]);
    if (!L || L.slug !== slug || L.cap !== c - 1) return;
    if (L.prox) URL.revokeObjectURL(L.prox.url);
    L.prox = { c, slug, url: URL.createObjectURL(blob) };
  } catch {}
}

/* -------- destaque da frase atual */
function segsAtivos(segs, t) {
  let lo = 0, hi = segs.length - 1, i = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (segs[m][3] <= t) { i = m; lo = m + 1; } else hi = m - 1; }
  if (i < 0 || t >= segs[i][4] + 0.05) return [];
  const out = [i];
  for (let j = i - 1; j >= 0 && segs[j][3] === segs[i][3]; j--) out.push(j);
  return out;
}

function atualizarDestaque(forcarScroll = false) {
  if (!L || L.cap < 0) return;
  const segs = L.tempos[L.cap]?.segs;
  if (!segs) return;
  const ativos = segsAtivos(segs, audio.currentTime);
  const chave = ativos.join(",");
  if (chave === L.segAtivos.join(",") && !forcarScroll) return;
  document.querySelectorAll("#l-texto .f.on").forEach((e) => e.classList.remove("on"));
  const sec = $(`#l-texto section[data-c="${L.cap}"]`);
  let primeiro = null;
  for (const k of ativos.sort((a, b) => a - b)) {
    const sp = sec?.querySelector(`.f[data-k="${k}"]`);
    if (sp) { sp.classList.add("on"); primeiro ||= sp; }
  }
  L.segAtivos = ativos;
  if (primeiro && (forcarScroll || (seguir && !audio.paused && Date.now() - ultimoToqueUsuario > 5000)))
    primeiro.scrollIntoView({ block: "center", behavior: forcarScroll ? "auto" : "smooth" });
}

["touchmove", "wheel"].forEach((ev) => window.addEventListener(ev, () => (ultimoToqueUsuario = Date.now()), { passive: true }));

/* -------- tocar a partir da frase tocada */
$("#l-texto").addEventListener("click", async (ev) => {
  const sp = ev.target.closest(".f");
  if (!sp || !L) return;
  destravarAudio();
  const c = +sp.closest("section").dataset.c;
  const seg = L.tempos[c]?.segs[+sp.dataset.k];
  if (!seg) return;
  ultimoToqueUsuario = 0;
  if (c === L.cap) { audio.currentTime = seg[3]; audio.play().catch(() => {}); }
  else await carregarCap(c, seg[3], true);
});

/* -------- controles */
const fmt = (s) => { s = Math.max(0, Math.floor(s || 0)); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = String(s % 60).padStart(2, "0"); return h ? `${h}:${String(m).padStart(2, "0")}:${x}` : `${m}:${x}`; };
const fmtVel = (v) => v.toFixed(v % 1 && (v * 10) % 1 ? 2 : 1).replace(".", ",") + "×";

$("#p-play").onclick = async () => {
  if (!L) return;
  if (!audio.paused && L.cap >= 0) return audio.pause();
  destravarAudio();
  if (L.cap < 0) {
    const pos = LS.get("pos:" + L.slug, { c: 0, t: 0 });
    if (!temAudio(pos.c)) {
      querTocar = true;
      $("#p-cap").textContent = (pos.c === 0 ? "Narrando o começo do livro" : "Narrando este trecho") + "… começa a tocar sozinho.";
      return vigiarNarracao();
    }
    return carregarCap(pos.c, pos.t || 0, true);
  }
  audio.play().catch(() => {});
};
$("#p-voltar").onclick = () => (audio.currentTime = Math.max(0, audio.currentTime - 15));
$("#p-avancar").onclick = () => (audio.currentTime = Math.min(audio.duration || 0, audio.currentTime + 15));
$("#p-vel").onclick = () => {
  const i = (VELOCIDADES.indexOf(LS.get("vel", 1)) + 1) % VELOCIDADES.length;
  audio.playbackRate = VELOCIDADES[i];
  LS.set("vel", VELOCIDADES[i]);
  $("#p-vel").textContent = fmtVel(VELOCIDADES[i]);
};
const barra = $("#p-barra");
let arrastando = false;
barra.addEventListener("input", () => { arrastando = true; $("#p-tempo").textContent = fmt((barra.value / 1000) * (audio.duration || 0)); });
barra.addEventListener("change", () => { audio.currentTime = (barra.value / 1000) * (audio.duration || 0); arrastando = false; atualizarDestaque(true); });

audio.addEventListener("play", () => ($("#p-play").textContent = "❚❚"));
audio.addEventListener("pause", () => { $("#p-play").textContent = "▶"; salvarPos(); });
audio.addEventListener("timeupdate", () => {
  if (!arrastando && audio.duration) barra.value = Math.round((audio.currentTime / audio.duration) * 1000);
  if (!arrastando) $("#p-tempo").textContent = fmt(audio.currentTime);
  atualizarDestaque();
  atualizarProgresso();
  if (Math.floor(audio.currentTime) % 5 === 0) salvarPos();
});
audio.addEventListener("ended", async () => {
  if (!L || L.cap < 0) return;
  const prox = L.cap + 1;
  if (prox >= L.livro.capitulos.length) { $("#p-cap").textContent = "Fim do livro"; return salvarPos(); }
  if (temAudio(prox)) return carregarCap(prox, 0, true);
  // a narração ainda não chegou aqui: guarda a posição e continua assim que o áudio chegar
  LS.set("pos:" + L.slug, { c: prox, t: 0, y: Math.round(scrollY), n: L.livro.capitulos.length });
  L.cap = -1;
  querTocar = true;
  $("#p-cap").textContent = "Narrando o próximo trecho… continua sozinho.";
  vigiarNarracao();
});

function salvarPos() {
  if (!L) return;
  const ant = LS.get("pos:" + L.slug, { c: 0, t: 0 });
  LS.set("pos:" + L.slug, { c: L.cap >= 0 ? L.cap : ant.c, t: L.cap >= 0 ? audio.currentTime : ant.t, y: Math.round(scrollY), n: L.livro.capitulos.length });
}
let tScroll = 0;
window.addEventListener("scroll", () => { if (L && Date.now() - tScroll > 1500) { tScroll = Date.now(); salvarPos(); atualizarProgresso(); } }, { passive: true });
document.addEventListener("visibilitychange", () => document.hidden && salvarPos());
window.addEventListener("pagehide", salvarPos);

function atualizarProgresso() {
  if (!L) return;
  let frac;
  const d = L.meta.duracoes || [];
  const total = d.reduce((a, x) => a + (x || 0), 0);
  if (L.cap >= 0 && total && d.every((x) => x != null)) {
    const antes = d.slice(0, L.cap).reduce((a, x) => a + x, 0);
    frac = (antes + audio.currentTime) / total;
  } else {
    const h = document.documentElement.scrollHeight - innerHeight;
    frac = h > 0 ? scrollY / h : 0;
  }
  $("#l-progresso div").style.width = (Math.min(1, Math.max(0, frac)) * 100).toFixed(2) + "%";
}

/* -------- tela de bloqueio / fones */
function sessaoMidia() {
  if (!("mediaSession" in navigator) || !L) return;
  navigator.mediaSession.metadata = new MediaMetadata({
    title: L.livro.capitulos[L.cap].titulo,
    artist: L.livro.autor || "",
    album: L.livro.titulo,
    artwork: [{ src: "icon-512.png", sizes: "512x512", type: "image/png" }],
  });
  const ms = navigator.mediaSession;
  const h = (a, f) => { try { ms.setActionHandler(a, f); } catch {} };
  h("play", () => audio.play());
  h("pause", () => audio.pause());
  h("seekbackward", () => (audio.currentTime = Math.max(0, audio.currentTime - 15)));
  h("seekforward", () => (audio.currentTime = audio.currentTime + 15));
  h("seekto", (e) => (audio.currentTime = e.seekTime));
  h("previoustrack", () => (audio.currentTime > 5 ? (audio.currentTime = 0) : carregarCap(Math.max(0, L.cap - 1), 0, true)));
  h("nexttrack", () => temAudio(L.cap + 1) && carregarCap(L.cap + 1, 0, true));
}

/* -------- painel Aa */
$("#l-voltar").onclick = () => (location.hash = "#/");
$("#l-menu").onclick = () => ($("#l-painel").hidden = !$("#l-painel").hidden);
document.querySelectorAll("[data-fonte]").forEach((b) => (b.onclick = () => {
  fonte = Math.min(30, Math.max(14, fonte + +b.dataset.fonte));
  LS.set("fonte", fonte);
  document.documentElement.style.setProperty("--fonte", fonte + "px");
}));
$("#l-seguir").onclick = () => { seguir = !seguir; LS.set("seguir", seguir); $("#l-seguir").textContent = `Seguir narração: ${seguir ? "sim" : "não"}`; };
$("#l-offline").onclick = async () => {
  if (!L) return;
  const { slug } = L, n = L.livro.capitulos.length, msg = $("#l-offline-msg");
  let ok = 0;
  for (let c = 0; c < n; c++) {
    if (!L || L.slug !== slug) return;
    if (!temAudio(c)) continue;
    msg.textContent = ` ${c + 1}/${n}…`;
    try { await audioBlob(slug, c); await lerJSON(`biblioteca/${slug}/cap-${String(c).padStart(3, "0")}.json`, true); ok++; }
    catch (e) { msg.textContent = " " + e.message; return; }
  }
  msg.textContent = ` ${ok} capítulos salvos no iPhone.`;
};

rota();
