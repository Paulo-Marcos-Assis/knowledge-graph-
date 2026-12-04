/* =====================================================================
   Editor Visual de Grafo — validação de extrações (nível A/B do ajuste)
   Vocabulário: ontologia fr: (arquivo ontologia/fr_unificada.ttl)
   Modelo de dados: validacao/grafo_base.json (gerado) + anotacoes_kg.json (humano)
   ===================================================================== */
"use strict";

const $g = (sel) => document.querySelector(sel);
const $$g = (sel) => Array.from(document.querySelectorAll(sel));
const escg = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const NODE_STYLE = {
  "fr:Noticia":      { color: "#64748b", shape: "dot", size: 12, borderWidth: 1 },
  "fr:Pessoa":       { color: "#16a34a", shape: "dot", size: 20, borderWidth: 1 },
  "fr:Empresa":      { color: "#2563eb", shape: "dot", size: 20, borderWidth: 1 },
  "fr:OrgaoPublico": { color: "#0d9488", shape: "dot", size: 20, borderWidth: 1 },
  "fr:Municipio":    { color: "#0891b2", shape: "dot", size: 18, borderWidth: 1 },
  "fr:Localidade":   { color: "#0891b2", shape: "dot", size: 18, borderWidth: 1 },
  "fr:Licitacao":    { color: "#7c3aed", shape: "dot", size: 18, borderWidth: 1 },
  "fr:Fraude":       { color: "#ea580c", shape: "dot", size: 20, borderWidth: 1 },
  "fr:Role":         { color: "#a78bfa", shape: "dot", size: 16, borderWidth: 1 },
};
const FN_RING = "#f59e0b";      // origem humana (FN)
const OK_RING = "#16a34a";      // veredicto correto
const BAD_RING = "#dc2626";     // veredicto incorreto

const TIPO_FRAUDE_OPCOES = [
  "fr:FraudeLicitacao", "fr:DirecionamentoLicitacao", "fr:Superfaturamento",
  "fr:CartelConluio", "fr:DocumentoFalso", "fr:Corrupcao", "fr:Peculato",
  "fr:LavagemDinheiro", "fr:DesvioRecursosPublicos", "fr:FalsidadeIdeologica",
  "fr:FraudeContratual", "fr:FraudeBancaria", "fr:OutroTipo",
];
const STATUS_PESSOA_OPCOES = [
  "fr:StatusNaoInformado", "fr:Investigado", "fr:Denunciado", "fr:Condenado", "fr:Absolvido",
];
/* O base traz valores como "Condenado" (sem fr:), enquanto as opções usam
   "fr:Condenado". Comparamos sem o prefixo para o select mostrar o valor real;
   os values das opções continuam com fr: para o override exportar corretamente. */
const semPrefixo = (s) => String(s || "").replace(/^fr:/, "");

/* Regra única de nomeNormalizado — espelho de validacao/nome_norm.py.
   Usada ao criar nós FN para que o ouro nasça no padrão [A-Z0-9_]. */
const NOME_EXTRA = { "ø": "O", "Ø": "O", "æ": "AE", "Æ": "AE", "œ": "OE", "Œ": "OE",
                     "đ": "D", "Đ": "D", "ł": "L", "Ł": "L", "ß": "SS", "þ": "TH", "Þ": "TH" };
function slugifyNomeNormalizado(s, maxlen = 0) {
  let out = String(s || "")
    .replace(/[øØæÆœŒđĐłŁßþÞ]/g, (ch) => NOME_EXTRA[ch] || ch)
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toUpperCase().replace(/[^A-Z0-9]+/g, "_")
    .replace(/_+/g, "_").replace(/^_|_$/g, "");
  if (maxlen) out = out.slice(0, maxlen).replace(/_+$/g, "");
  return out;
}

const FILL = () => document.documentElement.dataset.theme === "dark" ? "#e2e8f0" : "#1c2733";
const MODE_KEY = "grafoModo";
const GET_MODE = () => {
  try { return localStorage.getItem(MODE_KEY) === "flat" ? "flat" : "kg"; } catch (_) { return "kg"; }
};
const SET_MODE = (m) => {
  G.modo = m;
  try { localStorage.setItem(MODE_KEY, m); } catch (_) {}
  const bFlat = document.getElementById("g-modo-flat");
  const bKg = document.getElementById("g-modo-kg");
  if (bFlat) bFlat.classList.toggle("active", m === "flat");
  if (bKg) bKg.classList.toggle("active", m === "kg");
};
const G_EXC = { urls: new Set(), ids: new Set(), fetched: false };
async function ensureExcluidas() {
  if (G_EXC.fetched) return;
  try {
    const r = await fetch("/api/grafo/excluidas");
    const d = await r.json();
    const docs = (d.docs || []).filter((x) => x && (x.url || x.id != null));
    G_EXC.urls = new Set(docs.map((x) => String(x.url || "")));
    G_EXC.ids = new Set(docs.map((x) => String(x.id ?? "")));
  } catch (_) { /* sem registro: tudo normal */ }
  G_EXC.fetched = true;
}
function isExcluidoId(d) {
  if (!d) return false;
  return (d.url && G_EXC.urls.has(String(d.url))) || G_EXC.ids.has(String(d.id));
}
function isExcluidaAtual() {
  if (!G.docData) return false;
  const u = G.docData.url ? String(G.docData.url) : "";
  return (u && G_EXC.urls.has(u)) || G_EXC.ids.has(String(G.docData.id));
}
function syncExcluidaUI() {
  const btn = document.getElementById("g-exclude");
  const banner = document.getElementById("g-excluded-banner");
  if (!btn || !banner) return;
  const on = !!isExcluidaAtual();
  btn.classList.toggle("active", on);
  btn.setAttribute("aria-pressed", on ? "true" : "false");
  btn.textContent = on ? "Excluir — não é fraude empresarial (desfazer)" : "Excluir — não é fraude empresarial";
  banner.classList.toggle("hidden", !on);
}
async function toggleExcluidaAtual() {
  if (!G.docData) return;
  const on = !isExcluidaAtual();
  const body = {
    id: G.docData.id,
    url: G.docData.url,
    title: G.docData.titulo || G.docData.title || "",
    excluido: on,
  };
  const r = await fetch("/api/grafo/excluidas/toggle", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) { showGrafoStatus("erro ao alterar exclusão", "erro"); return; }
  const d = await r.json();
  G_EXC.urls = new Set((d.docs || []).map((x) => String(x.url || "")));
  G_EXC.ids = new Set((d.docs || []).map((x) => String(x.id ?? "")));
  if (on) {
    G.anot.done = false;
    const c1 = document.getElementById("g-done"); const c2 = document.getElementById("g-done2");
    if (c1) c1.checked = false; if (c2) c2.checked = false;
    syncResumoGrafo(); queueSaveGrafo();
  }
  updateGrafoProgress();
  syncExcluidaUI();
  showGrafoStatus(on ? "documento marcado como fora do escopo" : "exclusão desfeita");
  if (on) setTimeout(nextPendingGrafo, 150);
}

const Q = (path) => {
  const m = G.modo || GET_MODE();
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}modo=${encodeURIComponent(m)}`;
};

const G = {
  inited: false,
  modo: "kg",
  docs: [],
  progresso: { total: 0, concluidos: 0, em_andamento: 0 },
  currentId: null,
  docData: null,
  anot: blankSlice(),
  predicados: {},
  classes: {},
  network: null,
  visNodes: null,
  visEdges: null,
  selected: null,          // { kind: "node"|"edge", id }
  edgeMode: false,
  edgeSrc: null,
  saveTimer: null,
  batchUndo: null,          // { docId, items: [{ kind, id, prev }] } — desfazer o último lote
};

function blankSlice() {
  return { verdicts_nodes: {}, verdicts_edges: {}, added_nodes: [], added_edges: [], overrides: {}, note: "", done: false };
}

window.ensureGrafo = async function () { await ensureGrafoImpl(); };

/* ---------------- inicialização (lazy na 1ª aba) ---------------- */

async function ensureGrafoImpl() {
  if (G.inited) return;
  G.inited = true;
  G.modo = GET_MODE();
  SET_MODE(G.modo);
  let r = await fetch(Q("/api/grafo/init"));
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    $g("#grafo-canvas").innerHTML =
      `<div style="padding:24px;color:var(--bad)">Grafo indisponível: ${escg(j.error || r.status)}<br>
       Rode <code>python3 scripts/grafo_preparar.py</code> uma vez e recarregue.</div>`;
    return;
  }
  const data = await r.json();
  G.docs = data.docs;
  G.progresso = data.progresso;
  updateGrafoProgress();
  populateJump();

  $g("#g-prev").onclick = () => openByIndex(curIndex() - 1);
  $g("#g-next").onclick = () => openByIndex(curIndex() + 1);
  $g("#g-next-pending").onclick = nextPendingGrafo;
  $g("#g-mark-all-correct").onclick = markAllVisibleCorrect;
  $g("#g-undo-batch").onclick = undoLastBatch;
  $g("#g-jump").onchange = (e) => { const v = parseInt(e.target.value, 10); if (!isNaN(v)) openByIndex(v); };
  $g("#g-done").onchange = (e) => { G.anot.done = e.target.checked; $g("#g-done2").checked = e.target.checked; syncResumoGrafo(); updateGrafoProgress(); queueSaveGrafo(); if (e.target.checked) setTimeout(nextPendingGrafo, 150); };
  $g("#g-done2").onchange = (e) => { G.anot.done = e.target.checked; $g("#g-done").checked = e.target.checked; syncResumoGrafo(); updateGrafoProgress(); queueSaveGrafo(); if (e.target.checked) setTimeout(nextPendingGrafo, 150); };
  $g("#g-fullscreen").onclick = () => toggleGraphFullscreen();
  $g("#g-note").oninput = (e) => { G.anot.note = e.target.value; queueSaveGrafo(); };
  $g("#g-hide-auto").onchange = renderNetwork;
  $g("#g-add-node").onclick = addNodeFromForm;
  $g("#g-add-edge-mode").onclick = toggleEdgeMode;
  $g("#g-export-ttl").onclick = () => { window.location.href = Q("/api/grafo/export"); };

  let alvo = null;
  try {
    const h = location.hash.match(/^#doc-(\d+)$/) || location.hash.match(/^#grafo-doc-(flat|kg)-(\d+)$/) || location.hash.match(/^#grafo-doc-(\d+)$/);
    if (h) {
      const id = parseInt(h[h.length - 1], 10);
      if (G.docs.find((d) => d.id === id)) alvo = id;
    }
  } catch (_) {}
  if (alvo === null) alvo = (G.docs.find((d) => !d.done && !d.started) || G.docs.find((d) => !d.done) || G.docs[0] || { id: 0 }).id;
  await openGrafoDoc(alvo);

  // alternância de fonte flat ↔ KG
  $$g(".grav-modo-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const m = btn.id === "g-modo-kg" ? "kg" : "flat";
      if (m === G.modo) return;
      await flushGrafoSave();
      SET_MODE(m);
      // carregar init do modo escolhido
      const r2 = await fetch(Q("/api/grafo/init"));
      if (!r2.ok) { showGrafoStatus("modo indisponível", "erro"); return; }
      const d2 = await r2.json();
      G.docs = d2.docs;
      G.progresso = d2.progresso;
      updateGrafoProgress();
      populateJump();
      const found = G.docs.find((dd) => dd.id === G.currentId) || G.docs[0];
      if (found) await openGrafoDoc(found.id); else await openGrafoDoc(G.docs[0].id);
    });
  });
}

function populateJump() {
  const sel = $g("#g-jump");
  sel.innerHTML = G.docs.map((d, i) =>
    `<option value="${i}">ID ${escg(d.id)} · ${i + 1}. ${escg((d.title || "").slice(0, 110))}</option>`).join("");
}

function curIndex() {
  return G.docs.findIndex((d) => d.id === G.currentId);
}

async function openByIndex(i) {
  if (i < 0 || i >= G.docs.length) return;
  await openGrafoDoc(G.docs[i].id);
}

function syncResumoGrafo() {
  const r = G.docs.find((d) => d.id === G.currentId);
  if (r) r.done = !!G.anot.done;
}

function updateGrafoProgress() {
  const arr = G.docs || [];
  const total = arr.length;
  let concluidos = 0, em_andamento = 0;
  for (const d of arr) {
    if (d.done || isExcluidoId(d)) concluidos += 1;
    else if (d.started || (d.verdicts || 0) > 0 || (d.added || 0) > 0 || d.note) em_andamento += 1;
  }
  const pct = total ? (concluidos / total) * 100 : 0;
  $g("#progress-fill").style.width = pct.toFixed(1) + "%";
  $g("#progress-text").textContent = `${concluidos}/${total} · grafo`;
}

/* ---------------- documentos ---------------- */

async function openGrafoDoc(id) {
  if (!G.docs.find((d) => d.id === id)) return;  // doc não faz parte do modo atual
  await flushGrafoSave();
  const r = await fetch(Q(`/api/grafo/doc/${id}`));
  if (!r.ok) { showGrafoStatus(`erro ao abrir doc ${id}`); return; }
  const data = await r.json();
  G.currentId = id;
  G.docData = data.doc;
  G.anot = Object.assign(blankSlice(), data.anot || {});
  await ensureExcluidas();
  G.anot.verdicts_nodes = G.anot.verdicts_nodes || {};
  G.anot.verdicts_edges = G.anot.verdicts_edges || {};
  G.anot.added_nodes = G.anot.added_nodes || [];
  G.anot.added_edges = G.anot.added_edges || [];
  G.anot.overrides = G.anot.overrides || {};
  G.predicados = data.predicados || {};
  G.classes = data.classes || {};
  G.selected = null;
  G.edgeMode = false;
  G.edgeSrc = null;
  G.batchUndo = null;
  const undoBtn = $g("#g-undo-batch"); if (undoBtn) undoBtn.disabled = true;
  const batchStatus = $g("#g-batch-status"); if (batchStatus) batchStatus.textContent = "";
  $g("#g-jump").value = String(curIndex());
  // ID da notícia sempre visível no topo (não só no card do nó Fraude)
  $g("#g-doc-id").textContent = `ID ${id}`;
  $g("#g-doc-id").title = `ID da notícia: ${id}`;
  $g("#g-title").textContent = data.doc.titulo || "(sem título)";
  const u = $g("#g-url");
  u.textContent = data.doc.url || "(sem url)";
  u.href = data.doc.url || "#";
  $g("#g-date").textContent = data.doc.date || "s/ data";
  $g("#g-done").checked = !!G.anot.done;
  $g("#g-done2").checked = !!G.anot.done;
  $g("#g-note").value = G.anot.note || "";
  $g("#g-text").textContent = data.doc.text || "(texto vazio)";
  $g("#g-turtle").textContent = data.doc.turtle || "(sem Turtle)";
  $g("#g-counter").textContent = `doc ${curIndex() + 1} de ${G.docs.length} (${G.modo === "kg" ? "KG" : "flat"})`;
  $g("#g-edge-hint").classList.add("hidden");
  syncExcluidaUI();
  $g("#g-add-edge-mode").classList.remove("btn", "active");
  history.replaceState(null, "", `#doc-${id}`);
  renderNetwork();
  renderSelected(null);
}

function toggleGraphFullscreen(force) {
  const html = document.documentElement;
  const on = typeof force === "boolean" ? force : !html.classList.contains("is-fullscreen-grafo");
  html.classList.toggle("is-fullscreen-grafo", on);
  document.body.style.overflow = on ? "hidden" : "";
  $g("#g-fullscreen").innerHTML = on ? "✕" : "⛶";
  $g("#g-fullscreen").title = on ? "Sair da tela cheia (Esc)" : "Tela cheia (Esc sai)";
  try { if (G.network) { G.network.redraw(); G.network.fit({ animation: false }); } } catch (_) {}
}

function nextPendingGrafo() {
  const arr = G.docs;
  const after = arr.slice(Math.max(0, curIndex()) + 1).find((d) => !d.done && !isExcluidoId(d));
  const pend = after || arr.find((d) => !d.done && !isExcluidoId(d));
  if (pend) openGrafoDoc(pend.id);
  else alert("Não há mais documentos pendentes de validação.");
}

/* ---------------- rede vis-network ---------------- */

function visColorForNode(n) {
  const base = (NODE_STYLE[n.type] || NODE_STYLE["fr:Pessoa"]).color;
  const v = G.anot.verdicts_nodes[n.id] || null;
  if (n.origin === "fn") return { background: base, border: FN_RING, borderWidth: 3 };
  if (v === "correct") return { background: base, border: OK_RING, borderWidth: 3 };
  if (v === "incorrect") return { background: base, border: BAD_RING, borderWidth: 3 };
  return { background: base, border: "rgba(0,0,0,.18)", borderWidth: 1 };
}

function toVisNode(n) {
  const st = NODE_STYLE[n.type] || NODE_STYLE["fr:Pessoa"];
  const col = visColorForNode(n);
  return {
    id: n.id,
    label: n.label || n.id,
    shape: st.shape,
    size: st.size,
    color: { background: col.background, border: col.border,
             highlight: { background: col.background, border: "#0f172a" } },
    borderWidth: col.borderWidth,
    font: { color: FILL(), size: 11, face: "Segoe UI", strokeWidth: 0 },
    title: `${n.type}${n.origin === "fn" ? " · FN (adicionado por você)" : ""}\n${n.mencaoOriginal || n.label || ""}`,
    _raw: n,
  };
}

function toVisEdge(e) {
  const v = G.anot.verdicts_edges[e.id] || null;
  const color = v === "correct" ? OK_RING : v === "incorrect" ? BAD_RING
    : e.origin === "fn" ? FN_RING : "#94a3b8";
  const dashed = !!e.auto;
  return {
    id: e.id,
    from: e.s,
    to: e.o,
    label: String(e.p || "").replace(/^fr:/, ""),
    arrows: { to: { enabled: true, scaleFactor: 0.5 } },
    dashes: dashed,
    width: dashed ? 1 : 1.6,
    color: { color, highlight: "#0f172a" },
    font: { color: "#64748b", size: 9, align: "top", background: "#ffffffb3", strokeWidth: 0 },
    smooth: { enabled: true, type: "dynamic", roundness: 0.25 },
    _raw: e,
  };
}

function renderNetwork() {
  const container = $g("#grafo-canvas");
  const hideAuto = $g("#g-hide-auto").checked;
  const visNodes = (G.docData?.nodes || []).map(toVisNode);
  const visEdges = (G.docData?.edges || []).filter((e) => !(hideAuto && e.auto)).map(toVisEdge);

  const opts = {
    nodes: { shadow: { enabled: true, size: 6, x: 0, y: 2, color: "rgba(15,23,42,.18)" } },
    edges: { shadow: false },
    // vis-network create ResizeObserver on the container; loop firing can spam
    // benign "ResizeObserver loop completed with undelivered notifications".
    // Disable autoResize and respond to window.resize ourselves.
    autoResize: false,
    physics: {
      barnesHut: { gravitationalConstant: -3200, centralGravity: 0.15, springLength: 130, springConstant: 0.04, damping: 0.45 },
      stabilization: { enabled: true, iterations: 250, fit: true },
    },
    interaction: { hover: true, tooltipDelay: 120, multiselect: false, selectConnectedEdges: false },
  };

  if (G.network) {
    G.visNodes.clear(); G.visNodes.add(visNodes);
    G.visEdges.clear(); G.visEdges.add(visEdges);
    G.network.setOptions(opts);
  } else {
    G.visNodes = new vis.DataSet(visNodes);
    G.visEdges = new vis.DataSet(visEdges);
    G.network = new vis.Network(container, { nodes: G.visNodes, edges: G.visEdges }, opts);
    G.network.on("selectNode", (p) => { if (!G.edgeMode && p.nodes.length) selectElement("node", p.nodes[0]); });
    G.network.on("selectEdge", (p) => { if (!G.edgeMode && p.edges.length) selectElement("edge", p.edges[0]); });
    G.network.on("deselectNode", () => { if (!G.edgeMode) renderSelected(null); });
    G.network.on("deselectEdge", () => { if (!G.edgeMode) renderSelected(null); });
    G.network.on("click", (p) => {
      if (!G.edgeMode) return;
      if (p.nodes.length) edgeModeClick(p.nodes[0]);
    });
    G.network.on("stabilizationIterationsDone", () => G.network.setOptions({ physics: false }));
  }
}

/* ---------------- seleção / painel lateral ---------------- */

function findElement(kind, id) {
  const list = kind === "node" ? (G.docData?.nodes || []) : (G.docData?.edges || []);
  return list.find((x) => x.id === id) || null;
}

function selectElement(kind, id) {
  G.selected = { kind, id };
  renderSelected(G.selected);
}

function renderSelected(sel) {
  const box = $g("#g-selected");
  if (!sel) { box.innerHTML = `<p class="counter">Clique num nó ou aresta para validar.</p>`; return; }
  const el = findElement(sel.kind, sel.id);
  if (!el) { box.innerHTML = `<p class="counter">Elemento não encontrado.</p>`; return; }

  const isFn = el.origin === "fn";
  const originBadge = isFn ? `<span class="grav-origin fn">FN · você</span>` : `<span class="grav-origin llm">LLM</span>`;
  const kindBadge = sel.kind === "node"
    ? `<span class="grav-kind">${escg(String(el.type || "").replace(/^fr:/, ""))}</span>`
    : `<span class="grav-kind">aresta · ${escg(String(el.p || "").replace(/^fr:/, ""))}</span>`;
  const v = (sel.kind === "node" ? G.anot.verdicts_nodes : G.anot.verdicts_edges)[el.id] || null;

  let html = `<h3>${kindBadge} ${originBadge}</h3>`;
  html += `<div class="fname">${escg(el.label || el.id)}</div>`;
  html += `<div class="meta">notícia: ID ${escg(String(G.currentId))}</div>`;
  if (sel.kind === "node" && el.nomeNormalizado) html += `<div class="meta">nomeNormalizado: ${escg(el.nomeNormalizado)}<br>id: ${escg(el.id)}</div>`;
  if (sel.kind === "edge") html += `<div class="meta">${escg(labelOf(el.s))} → ${escg(labelOf(el.o))}<br>id: ${escg(el.id)}</div>`;

  // atributos editáveis conforme a classe
  html += `<div class="grav-attrs">`;
  if (sel.kind === "node") {
    if (!isFn) {
      html += `<div><label>Label exibido (override)</label><input id="g-edit-label" value="${escg(el.label || "")}" placeholder="nome exibido no nó…"></div>`;
    }
    if (el.type === "fr:Role") {
      html += `<div><label>Cargo (Role)</label><input id="g-edit-cargo" value="${escg(el.cargo || el.label || "")}"></div>`;
    }
    if (el.type === "fr:Fraude") {
      html += `<div><label>tipoFraude (vocabulário)</label><select id="g-edit-tipofraude">${
        TIPO_FRAUDE_OPCOES.map((o) => `<option value="${o}" ${semPrefixo(o) === semPrefixo(el.tipoFraude) ? "selected" : ""}>${semPrefixo(o)}</option>`).join("")
      }</select></div>`;
      html += `<div><label>trechoOrigem (frase-suporte da notícia)</label><textarea id="g-edit-trecho" rows="2" placeholder="Cole a frase da notícia que sustenta a fraude…">${escg(el.trechoOrigem || "")}</textarea></div>`;
      html += `<div><label>mencaoOriginal (frase da notícia, sem nome de operação)</label><input id="g-edit-mencao" value="${escg(el.mencaoOriginal || "")}" placeholder="ex.: golpe do dólar"></div>`;
      html += `<div><label>nomeNormalizado ([A-Z0-9_])</label><input id="g-edit-nomenorm" value="${escg(el.nomeNormalizado || "")}" placeholder="ex.: GOLPE_DO_DOLAR"></div>`;
    }
    if (el.type === "fr:Pessoa") {
      html += `<div><label>statusPessoa (LGPD)</label><select id="g-edit-statuspessoa">${
        STATUS_PESSOA_OPCOES.map((o) => `<option value="${o}" ${semPrefixo(o) === semPrefixo(el.statusPessoa) ? "selected" : ""}>${semPrefixo(o)}</option>`).join("")
      }</select></div>`;
    }
  } else if (el.p === "fr:relacionadaCom") {
    html += `<div><label>tipoRelacao</label><input id="g-edit-tiporelacao" value="${escg(el.tipoRelacao || "")}" placeholder="ex.: irmão, representante…"></div>`;
  }
  html += `</div>`;

  // veredictos (apenas origem llm)
  html += `<div class="verdict-row">`;
  if (!isFn) {
    html += `<button class="grav-btn ok ${v === "correct" ? "active" : ""}" id="g-v-ok">✓ correta</button>
             <button class="grav-btn bad ${v === "incorrect" ? "active" : ""}" id="g-v-bad">✗ incorreta</button>`;
  } else {
    html += `<span class="counter" style="align-self:center">Item adicionado por você — conta como FN.</span>`;
  }
  if (isFn) html += `<button class="grav-btn del" id="g-del" title="Remover este item adicionado">✕ excluir</button>`;
  html += `</div>`;

  box.innerHTML = html;

  // binding
  if (!isFn) {
    $("#g-v-ok").onclick = () => setVerdictGrafo(sel.kind, el.id, "correct");
    $("#g-v-bad").onclick = () => setVerdictGrafo(sel.kind, el.id, "incorrect");
  } else {
    $("#g-del").onclick = () => removeFnElement(sel.kind, el.id);
  }
  if (sel.kind === "node") {
    if (!isFn) $("#g-edit-label").oninput = (e) => setOverrideOrFn(el, "label", e.target.value);
    if (el.type === "fr:Role") $("#g-edit-cargo").oninput = (e) => setOverrideOrFn(el, "cargo", e.target.value);
    if (el.type === "fr:Fraude") {
      $("#g-edit-tipofraude").onchange = (e) => setOverrideOrFn(el, "tipoFraude", e.target.value);
      $("#g-edit-trecho").oninput = (e) => setOverrideOrFn(el, "trechoOrigem", e.target.value);
      $("#g-edit-mencao").oninput = (e) => setOverrideOrFn(el, "mencaoOriginal", e.target.value.trim());
      $("#g-edit-nomenorm").oninput = (e) => setOverrideOrFn(el, "nomeNormalizado", slugifyNomeNormalizado(e.target.value));
    }
    if (el.type === "fr:Pessoa") $("#g-edit-statuspessoa").onchange = (e) => setOverrideOrFn(el, "statusPessoa", e.target.value);
  } else if (el.p === "fr:relacionadaCom") {
    $("#g-edit-tiporelacao").oninput = (e) => setOverrideOrFn(el, "tipoRelacao", e.target.value);
  }
}

function labelOf(id) {
  const el = findElement("node", id);
  return el ? (el.label || el.id) : id;
}

function setOverrideOrFn(el, field, value) {
  const isFn = el.origin === "fn";
  if (isFn) {
    const list = G.docData.nodes.includes(el) ? G.anot.added_nodes : G.anot.added_edges;
    const target = list.find((x) => x.id === el.id);
    if (target) target[field] = value;
    const nodeObj = G.docData.nodes.find((n) => n.id === el.id);
    if (nodeObj) { nodeObj[field] = value; nodeObj.label = field === "cargo" ? value : (field === "label" ? value : nodeObj.label); }
    renderNetwork();
    return queueSaveGrafo();
  }
  const ov = (G.anot.overrides[el.id] = G.anot.overrides[el.id] || {});
  ov[field] = value;
  const nodeObj = G.docData.nodes.find((n) => n.id === el.id);
  if (nodeObj) {
    nodeObj[field] = value;
    if (field === "cargo" || field === "label") nodeObj.label = value;
  }
  if (field === "label" || field === "cargo") {
    try { G.visNodes.update({ id: el.id, label: nodeObj ? nodeObj.label : value }); } catch (_) {}
  } else {
    renderNetwork();
  }
  queueSaveGrafo();
}

function applyVerdictVisual(kind, el) {
  const target = findElement(kind, el.id);
  if (!target) return;
  if (kind === "node") {
    const col = visColorForNode(target);
    try {
      G.visNodes.update({
        id: target.id,
        color: { background: col.background, border: col.border,
                 highlight: { background: col.background, border: "#0f172a" } },
        borderWidth: col.borderWidth,
      });
    } catch (_) {}
  } else {
    try {
      const c = toVisEdge(target);
      G.visEdges.update({ id: target.id, color: c.color });
    } catch (_) {}
  }
}

function verdictBucket(kind) {
  return kind === "node" ? G.anot.verdicts_nodes : G.anot.verdicts_edges;
}

function setVerdictValue(kind, id, val) {
  // Escrita direta (sem toggle): usada pelo lote e pelo desfazer.
  const bucket = verdictBucket(kind);
  if (val === null || val === undefined || val === "") delete bucket[id];
  else bucket[id] = val;
  const el = findElement(kind, id);
  if (el) applyVerdictVisual(kind, el);
}

function setVerdictGrafo(kind, id, val) {
  const bucket = verdictBucket(kind);
  const anterior = bucket[id] || null;
  setVerdictValue(kind, id, anterior === val ? null : val);
  renderSelected(G.selected);
  queueSaveGrafo();
}

// Elementos visíveis que ainda não têm veredito. Arestas estruturais
// (menciona/relataFraude, auto) nunca entram no lote.
function visibleUnjudged() {
  if (!G.docData || !G.anot) return [];
  const vn = G.anot.verdicts_nodes || {};
  const ve = G.anot.verdicts_edges || {};
  const alvos = [];
  for (const n of (G.docData.nodes || [])) {
    if (!vn[n.id]) alvos.push({ kind: "node", id: n.id, label: n.label || n.id });
  }
  for (const e of (G.docData.edges || [])) {
    if (e.auto || e.p === "fr:menciona" || e.p === "fr:relataFraude") continue;
    if (!ve[e.id]) alvos.push({ kind: "edge", id: e.id, label: e.p || e.id });
  }
  return alvos;
}

function markAllVisibleCorrect() {
  const alvos = visibleUnjudged();
  if (!alvos.length) {
    alert("Nada a marcar: todos os elementos visíveis já têm veredito.");
    return;
  }
  const ok = window.confirm(
    `Marcar ${alvos.length} elementos visíveis como corretos?\n\n` +
    "Apenas elementos sem veredito entram. Menções estruturais são ignoradas. " +
    "Você pode desfazer este lote uma vez."
  );
  if (!ok) return;
  const snapshot = alvos.map((a) => ({
    kind: a.kind, id: a.id, prev: verdictBucket(a.kind)[a.id] || null,
  }));
  for (const a of alvos) setVerdictValue(a.kind, a.id, "correct");
  G.batchUndo = { docId: G.currentId, items: snapshot };
  const undoBtn = $g("#g-undo-batch"); if (undoBtn) undoBtn.disabled = false;
  const batchStatus = $g("#g-batch-status");
  if (batchStatus) batchStatus.textContent = `${alvos.length} marcados ✓ · desfazer disponível`;
  renderSelected(G.selected);
  queueSaveGrafo();
}

function undoLastBatch() {
  const lote = G.batchUndo;
  if (!lote || lote.docId !== G.currentId) {
    alert("Não há lote para desfazer neste documento.");
    return;
  }
  if (!window.confirm(`Desfazer o último lote (${lote.items.length} elementos)?`)) return;
  for (const it of lote.items) {
    // Se o usuário mudou o elemento depois do lote, preserva a mudança manual.
    if ((verdictBucket(it.kind)[it.id] || null) !== "correct") continue;
    setVerdictValue(it.kind, it.id, it.prev);
  }
  G.batchUndo = null;
  const undoBtn = $g("#g-undo-batch"); if (undoBtn) undoBtn.disabled = true;
  const batchStatus = $g("#g-batch-status");
  if (batchStatus) batchStatus.textContent = "lote desfeito";
  renderSelected(G.selected);
  queueSaveGrafo();
}

function removeFnElement(kind, id) {
  if (kind === "node") {
    G.anot.added_nodes = G.anot.added_nodes.filter((n) => n.id !== id);
    G.anot.added_edges = G.anot.added_edges.filter((e) => e.s !== id && e.o !== id);
    G.docData.nodes = G.docData.nodes.filter((n) => n.id !== id);
    G.docData.edges = G.docData.edges.filter((e) => e.s !== id && e.o !== id);
  } else {
    G.anot.added_edges = G.anot.added_edges.filter((e) => e.id !== id);
    G.docData.edges = G.docData.edges.filter((e) => e.id !== id);
  }
  G.selected = null;
  renderNetwork();
  renderSelected(null);
  queueSaveGrafo();
}

/* ---------------- adicionar nó / aresta (FN) ---------------- */

function addNodeFromForm() {
  const cls = $g("#g-add-class").value;
  const label = $g("#g-add-label").value.trim();
  if (!label) { showGrafoStatus("digite o rótulo do item", "erro"); return; }
  const key = Date.now().toString(36) + Math.floor(Math.random() * 1e4);
  const id = `fn:${G.currentId}:${key}`;
  const nn = slugifyNomeNormalizado(label) || `FN_${key.toUpperCase()}`;
  const node = { id, type: cls, label, mencaoOriginal: label, nomeNormalizado: nn, origin: "fn" };
  if (cls === "fr:Role") node.cargo = label;
  if (cls === "fr:Fraude") node.tipoFraude = "fr:OutroTipo";
  if (cls === "fr:Pessoa") node.statusPessoa = "fr:StatusNaoInformado";
  G.anot.added_nodes.push(node);
  G.docData.nodes.push(node);
  $g("#g-add-label").value = "";
  renderNetwork();
  queueSaveGrafo();
  showGrafoStatus("item FN adicionado");
}

function toggleEdgeMode() {
  G.edgeMode = !G.edgeMode;
  G.edgeSrc = null;
  $g("#g-edge-hint").classList.toggle("hidden", !G.edgeMode);
  $g("#g-add-edge-mode").classList.toggle("active", G.edgeMode);
}

function edgeModeClick(nodeId) {
  if (!G.edgeSrc) {
    G.edgeSrc = nodeId;
    showGrafoStatus(`origem: ${labelOf(nodeId)} — clique no destino (Esc cancela)`);
    return;
  }
  const from = G.edgeSrc, to = nodeId;
  if (from === to) { showGrafoStatus("origem e destino são o mesmo nó", "erro"); return; }
  const pred = $g("#g-add-predicate").value;
  const key = Date.now().toString(36) + Math.floor(Math.random() * 1e4);
  const edge = { id: `fn:${G.currentId}:e:${key}`, s: from, p: pred, o: to, origin: "fn" };
  G.anot.added_edges.push(edge);
  G.docData.edges.push(edge);
  G.edgeMode = false;
  G.edgeSrc = null;
  $g("#g-edge-hint").classList.add("hidden");
  renderNetwork();
  queueSaveGrafo();
  showGrafoStatus("aresta FN adicionada");
}

/* ---------------- salvamento ---------------- */

function queueSaveGrafo() {
  const s = $g("#g-save-status");
  if (s) s.textContent = "…";
  clearTimeout(G.saveTimer);
  G.saveTimer = setTimeout(flushGrafoSave, 400);
}

async function flushGrafoSave() {
  clearTimeout(G.saveTimer);
  if (G.currentId === null || !G.anot) return;
  const payload = JSON.parse(JSON.stringify({
    verdicts_nodes: G.anot.verdicts_nodes || {},
    verdicts_edges: G.anot.verdicts_edges || {},
    added_nodes: G.anot.added_nodes || [],
    added_edges: G.anot.added_edges || [],
    overrides: G.anot.overrides || {},
    note: G.anot.note || "",
    done: !!G.anot.done,
  }));
  const r = await fetch(Q(`/api/grafo/doc/${G.currentId}`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (r.ok) {
    const d = await r.json();
    G.progresso = d.progresso;
    updateGrafoProgress();
    const s = $g("#g-save-status"); if (s) s.textContent = "salvo ✓";
  } else {
    showGrafoStatus("erro ao salvar", "erro");
  }
}

function showGrafoStatus(msg, tipo) {
  const s = $g("#g-save-status");
  if (!s) return;
  s.textContent = msg;
  s.style.color = tipo === "erro" ? "var(--bad)" : "var(--muted)";
  if (tipo !== "erro") setTimeout(() => { s.textContent = ""; }, 2500);
}

/* ---------------- métricas KG (opção "Grafo KG" na aba Métricas) ---------------- */

async function loadMetricasGrafo() {
  const todos = $g("#m-todos").checked ? "1" : "0";
  const out = $g("#metricas-out");
  out.innerHTML = "<div class='m-card'>Calculando (KG)…</div>";
  const r = await fetch(Q(`/api/grafo/metrics?todos=${todos}`));
  const m = await r.json();
  if (m.error) { out.innerHTML = `<div class='m-card'>${escg(m.error)}</div>`; return; }

  const pct = (x) => (x * 100).toFixed(1) + "%";
  $g("#m-scope").textContent = `${m.docs_avaliados}/${m.docs_totais} documentos avaliados` +
    (m.pendentes_itens ? ` · ${m.pendentes_itens} elementos sem veredicto` : "");

  const rows = Object.values(m.por_elemento);
  const row = (a) => `<tr><td>${escg(a.label)}</td><td>${a.tp}</td><td>${a.fp}</td><td>${a.fn}</td>
    <td>${pct(a.precisao)}</td><td>${pct(a.recall)}</td><td><b>${pct(a.f1)}</b></td></tr>`;
  const nodesHtml = rows.filter((a) => a.kind === "nó").map(row).join("");
  const edgesHtml = rows.filter((a) => a.kind === "aresta").map(row).join("");

  out.innerHTML = `
    <div class="m-card"><h3>Por tipo de nó</h3><table class="m">
      <thead><tr><th>Tipo</th><th>TP</th><th>FP</th><th>FN</th><th>Precisão</th><th>Recall</th><th>F1</th></tr></thead>
      <tbody>${nodesHtml}</tbody></table></div>
    <div class="m-card"><h3>Por tipo de aresta</h3><table class="m">
      <thead><tr><th>Relação</th><th>TP</th><th>FP</th><th>FN</th><th>Precisão</th><th>Recall</th><th>F1</th></tr></thead>
      <tbody>${edgesHtml}</tbody></table></div>
    <div class="m-card"><h3>Geral</h3><table class="m">
      <thead><tr><th>Média</th><th>Precisão</th><th>Recall</th><th>F1</th></tr></thead><tbody>
      <tr><td>MICRO (soma TP/FP/FN)</td><td>${pct(m.micro.precisao)}</td><td>${pct(m.micro.recall)}</td><td><b>${pct(m.micro.f1)}</b></td></tr>
      <tr><td>MACRO (média dos tipos)</td><td>${pct(m.macro.precisao)}</td><td>${pct(m.macro.recall)}</td><td><b>${pct(m.macro.f1)}</b></td></tr>
      <tr class="total"><td> micro</td><td colspan="3">${pct(m.micro.acuracia_)}</td></tr>
      </tbody></table></div>
    <p class="counter" style="padding:0 4px">Ares “menciona/relataFraude” auto-geradas não entram na métrica. Itens FN adicionados por você contam como FN. Derivado de grafo flat — valide os docs concluídos para números reais.</p>`;
}
window.loadMetricasGrafo = loadMetricasGrafo;

/* ---------------- atalhos de teclado da aba grafo ---------------- */

document.addEventListener("keydown", (e) => {
  const view = $g("#view-grafo");
  if (view.classList.contains("hidden")) return;
  const tag = (document.activeElement || {}).tagName || "";
  if (/INPUT|TEXTAREA|SELECT/.test(tag) && !(e.ctrlKey && e.key === "Enter")) return;

  if (e.ctrlKey && e.key === "Enter") {
    e.preventDefault();
    G.anot.done = !G.anot.done;
    $g("#g-done").checked = G.anot.done;
    $g("#g-done2").checked = G.anot.done;
    syncResumoGrafo();
    updateGrafoProgress();
    queueSaveGrafo();
    if (G.anot.done) setTimeout(nextPendingGrafo, 150);
    return;
  }

  // fullscreen exit (antes do modo aresta)
  if (e.key === "Escape" && document.documentElement.classList.contains("is-fullscreen-grafo")) { toggleGraphFullscreen(false); return; }
  if (e.key === "Escape" && G.edgeMode) { G.edgeMode = false; G.edgeSrc = null; $g("#g-edge-hint").classList.add("hidden"); return; }
  if (e.ctrlKey && e.key === "ArrowLeft") { e.preventDefault(); openByIndex(curIndex() - 1); return; }
  if (e.ctrlKey && e.key === "ArrowRight") { e.preventDefault(); openByIndex(curIndex() + 1); return; }
  // atalhos de letra simples apenas SEM modificadores — Ctrl/Cmd/Alt+C, +X, +P devem funcionar normalmente (copiar/colar/imprimir não são veredictos)
  if (!e.ctrlKey && !e.metaKey && !e.altKey) {
    if (e.key === "p") { e.preventDefault(); nextPendingGrafo(); return; }
    if (e.key === "c" && G.selected) { e.preventDefault(); setVerdictGrafo(G.selected.kind, G.selected.id, "correct"); return; }
    if (e.key === "x" && G.selected) { e.preventDefault(); setVerdictGrafo(G.selected.kind, G.selected.id, "incorrect"); return; }
  }
});

document.getElementById("tab-grafo").addEventListener("click", window.ensureGrafo);

// vis-network sem autoResize: redimensionar manualmente
window.addEventListener("resize", () => {
  try { if (G.network) G.network.redraw(); } catch (_) {}
});

// botão de exclusão (fora do escopo de fraude empresarial)
try { document.getElementById("g-exclude").addEventListener("click", toggleExcluidaAtual); } catch (_) {}

// Se o usuário estava na aba Grafo antes do reload, inicializa já (F5 restoration)
try { if (localStorage.getItem("tab") === "grafo") window.ensureGrafo(); } catch (_) {}
