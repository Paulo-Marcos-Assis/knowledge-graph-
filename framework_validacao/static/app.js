/* Ferramenta de validação de extrações — IE_COMPANIES */

const ATTRS = ["empresas", "pessoas", "cargo", "municipios", "fraudes"];
const ATTR_LABEL = { empresas: "Empresa(s)", pessoas: "Pessoa(s)", cargo: "Cargo", municipios: "Município(s)", fraudes: "Fraude" };

// Novos atributos para anotações manuais quando CSV está limpo
const MANUAL_ATTRS = ["empresas", "pessoas", "cargo", "municipios", "fraudes"];

const state = {
  resumo: [],
  progresso: {},
  currentId: null,
  doc: null,
  anot: null,
  saveTimer: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------------- normalização com mapa de índices ---------------- */

function buildNormMap(str) {
  const chars = Array.from(str);
  const starts = [], ends = [];
  let off = 0;
  for (const ch of chars) { starts.push(off); off += ch.length; ends.push(off); }

  let norm = "";
  const map = [];
  let spacePending = false;
  for (let i = 0; i < chars.length; i++) {
    const base = chars[i].normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    if (/^[a-z0-9]+$/.test(base)) {
      if (spacePending && norm.length) { norm += " "; map.push({ s: starts[i], e: ends[i] }); spacePending = false; }
      for (let k = 0; k < base.length; k++) { norm += base[k]; map.push({ s: starts[i], e: ends[i] }); }
    } else {
      spacePending = true;
    }
  }
  return { norm, map };
}

function normQuery(s) {
  return buildNormMap(s).norm;
}

const STOPWORDS = new Set(["da","de","do","dos","das","o","a","e","em","um","uma",
  "na","no","com","para","por","ao","aos","as","os","ou","s","à","pra","pro"]);

function tokenizeText(textNorm) {
  const toks = [];
  let i = 0, n = textNorm.norm.length;
  while (i < n) {
    while (i < n && textNorm.norm[i] === " ") i++;
    const s = i;
    while (i < n && textNorm.norm[i] !== " ") i++;
    if (i > s) {
      const a = textNorm.map[s], b = textNorm.map[i - 1];
      toks.push({ w: textNorm.norm.slice(s, i), s: a.s, e: b.e });
    }
  }
  return toks;
}

/* Match por tokens do NOME, com tolerância a palavras no meio (gap) — resolve
   casos como corpo: "ex-prefeito de botuverá josé luiz colombi". */
function findRangesToken(toks, required, gap, minReq) {
  const out = [];
  if (!required.length) return out;
  let i = 0;
  while (i < toks.length) {
    if (toks[i].w !== required[0]) { i++; continue; }
    const firstStart = toks[i].s;
    let k = 1, j = i + 1, g = 0, lastEnd = toks[i].e, matched = 1;
    while (k < required.length && j < toks.length) {
      if (toks[j].w === required[k]) { matched++; lastEnd = toks[j].e; g = 0; k++; }
      else { g++; if (g > gap) break; }
      j++;
    }
    if (matched >= minReq) { out.push({ s: firstStart, e: lastEnd }); i = j; }
    else i++;
  }
  return out;
}

/* Fallback: substring exata (papel/descrição contíguos ao nome no texto). */
function findRangesContig(textNorm, query) {
  const ranges = [];
  if (!query) return ranges;
  let from = 0;
  while (true) {
    const i = textNorm.norm.indexOf(query, from);
    if (i === -1) break;
    const a = textNorm.map[i], b = textNorm.map[i + query.length - 1];
    if (a && b) ranges.push({ s: a.s, e: b.e });
    from = i + Math.max(1, query.length);
  }
  return ranges;
}

function itemMatchRanges(textNorm, toks, item) {
  const base = item.includes("(") ? item.slice(0, item.indexOf("(")) : item;
  const q = normQuery(base);
  const qw = q.split(" ").filter(Boolean);
  const required = qw.filter((w) => w.length >= 2 && !STOPWORDS.has(w));
  const minReq = required.length <= 1 ? 1 : Math.max(1, Math.ceil(required.length * 0.7));
  let ranges = findRangesToken(toks, required, 5, minReq);
  const full = normQuery(item);
  if (full) ranges = ranges.concat(findRangesContig(textNorm, full));
  return ranges;
}

/* ---------------- inicialização ---------------- */

window.addEventListener("error", (e) => {
  const c = document.querySelector(".notification-container, #notification-container");
  if (c) {
    const n = document.createElement("div");
    n.className = "notification error";
    const msg = e.message || "desconhecido";
    // ResizeObserver loop é um aviso benigno do navegador (vis-network) —
    // não representa falha. Ignora para não poluir o topo da página.
    if (/ResizeObserver loop/i.test(msg)) return;
    n.textContent = "Erro no app: " + msg + " (veja o console)";
    c.appendChild(n);
  }
  console.error("[app] erro:", e.error || e.message);
});

async function init() {
  const r = await fetch("/api/init");
  const data = await r.json();
  state.resumo = data.docs;
  state.progresso = data.progresso;
  updateProgress();

  $("#tab-validar").onclick = () => showView("validar");
  $("#tab-lista").onclick = () => { showView("lista"); renderLista(); };
  $("#tab-grafo").onclick = () => showView("grafo");
  $("#tab-metricas").onclick = () => { showView("metricas"); loadMetricas(); };

  $("#btn-prev").onclick = () => openDoc(state.currentId - 1);
  $("#btn-next").onclick = () => openDoc(state.currentId + 1);
  $("#btn-next-pending").onclick = nextPending;
  $("#btn-export").onclick = () => window.open("/api/export", "_blank");

  // tema claro/escuro
  const setTheme = (t) => {
    document.documentElement.dataset.theme = t;
    $("#btn-theme").textContent = t === "dark" ? "☀️" : "🌙";
    try { localStorage.setItem("tema", t); } catch (_) {}
  };
  $("#btn-theme").onclick = () =>
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  let temaSalvo;
  try { temaSalvo = localStorage.getItem("tema"); } catch (_) {}
  setTheme(temaSalvo || (matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));

  $("#doc-jump").onchange = (e) => {
    const v = parseInt(e.target.value, 10);
    if (!isNaN(v)) openDoc(v - 1);
    e.target.value = "";
  };
  $("#chk-done").onchange = (e) => {
    state.anot.done = e.target.checked;
    if (state.anot.done && !state.anot.verdicts) state.anot.verdicts = {};
    queueSave();
    syncResumo();
  };
  $("#doc-note").oninput = (e) => {
    state.anot.note = e.target.value;
    queueSave();
  };
  for (const a of ATTRS) {
    $(`#add-${a}`).onkeydown = async (e) => {
      if (e.key !== "Enter") return;
      const raw = e.target.value.trim();
      if (!raw) return;

      // cargo para pessoa N: "N: cargo" ou "N> cargo" (ex.: "1: presidente" ou "1> presidente")
      // - pessoa EXTRAÍDA (N <= nº pessoas extraídas): anexa ao slot doc.cargo[N-1]
      //   com " ; " e salva no documento (dado corrigido, chip normal).
      // - pessoa ADICIONADA (FN, N > nº extraídas): anexa ao item correspondente
      //   de added.cargo com " ; " (chip vermelho FN, numeração alinhada).
      if (a === "cargo" && /^(\d+)\s*[>:]\s*(.+)$/.test(raw)) {
        const m = raw.match(/^(\d+)\s*[>:]\s*(.+)$/);
        const n = parseInt(m[1], 10);
        const idx = n - 1;
        const novoTxt = m[2].trim();
        const nPessoasDoc = (state.doc["pessoas"] || []).length;

        if (idx < nPessoasDoc) {
          const arr = state.doc["cargo"] = state.doc["cargo"] || [];
          while (arr.length <= idx) arr.push("");
          const atual = (arr[idx] || "").trim();
          const incorreto = ((state.anot.verdicts || {}).cargo || {})[String(idx)] === "incorrect";
          if (atual && !incorreto) {
            // O MODELO extraiu um cargo e o usuario acrescenta outro → correção
            // de dados do documento (chip normal), anexado com " ; ".
            arr[idx] = `${atual} ; ${novoTxt}`;
            e.target.value = "";
            renderChips();
            try {
              const r = await fetch(`/api/doc/${state.currentId}/attrs`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cargo: arr }),
              });
              if (!r.ok) throw new Error(await r.text());
              showNotification(`Cargo adicional gravado na pessoa ${n}`);
            } catch (err) {
              console.error(err);
              showNotification("Erro ao salvar cargo adicional", "error");
            }
          } else {
            // Slot VAZIO ou marcado ✗ (extraction do modelo é FP) = omissão/extracao
            // errada → o cargo correto entra como FN ancorado neste slot.
            state.anot.added = state.anot.added || {};
            state.anot.added.cargo = state.anot.added.cargo || [];
            state.anot.cargo_slots = state.anot.cargo_slots || {};
            const j = state.anot.added.cargo.length;
            state.anot.added.cargo.push(novoTxt);
            state.anot.cargo_slots[String(j)] = idx;
            e.target.value = "";
            renderChips();
            renderHighlights();
            queueSave();
            showNotification(`Cargo da pessoa ${n} registrado como FN (omissão do modelo)`);
          }
        } else {
          // pessoa adicionada por você (FN) → anexa no added.cargo correspondente
          const pAdded = idx - nPessoasDoc; // índice desta pessoa na lista added.pessoas
          const slotsVazios = (state.doc["cargo"] || []).filter((c) => !c || !String(c).trim()).length;
          const posAlvo = slotsVazios + pAdded; // added.cargo consome slots vazios antes
          const list = (state.anot.added = state.anot.added || {})["cargo"] =
            state.anot.added["cargo"] || [];
          while (list.length < posAlvo) list.push("");
          if (list[posAlvo] && String(list[posAlvo]).trim()) {
            list[posAlvo] = `${list[posAlvo].trim()} ; ${novoTxt}`;
          } else {
            list[posAlvo] = novoTxt;
          }
          e.target.value = "";
          renderChips();
          renderHighlights();
          queueSave();
          showNotification(`Cargo adicionado à pessoa ${n} (FN)`);
        }
        return;
      }

      (state.anot.added = state.anot.added || {})[a] = (state.anot.added[a] || []).concat([raw]);
      e.target.value = "";
      renderChips();
      renderHighlights();
      queueSave();
    };
  }

   $("#lista-busca").oninput = renderLista;
   $("#m-kind").onchange = loadMetricas;
   $("#m-refresh").onclick = loadMetricas;

   // Manual annotation save for clean CSV
   // (os elementos #save-manual-*/#manual-* são renderizados dinamicamente;
   //  o binding só é feito se existirem, para não quebrar o init)
   for (const a of MANUAL_ATTRS) {
     const btn = $(`#save-manual-${a}`);
     const input = $(`#manual-${a}`);
     if (!btn || !input) continue;
     btn.onclick = () => {
       const values = input.value.trim().split(/\n/).filter(v => v.trim());
       if (values.length > 0) {
         saveManualValues(a, values);
         input.value = '';
         loadManualValues();
       }
     };
   }

      
   

   // Initialize manual annotation UI
   setupManualAnnotationUI();

   // Check health status on startup (não bloqueia)
    checkHealth().catch(() => {});

    // Abrir a aba onde o usuário estava na última vez (default: Grafo)
    let tabIni = null;
    try { tabIni = localStorage.getItem("tab"); } catch (_) {}
    if (!["validar", "lista", "grafo", "metricas"].includes(tabIni)) tabIni = "grafo";
    showView(tabIni);
    // retomar o doc que estava aberto antes do F5 (hash #doc-N)
    let alvo = null;
    const m = location.hash.match(/^#doc-(\d+)$/);
    if (m) {
      const idAlvo = parseInt(m[1], 10);
      alvo = state.resumo.find((d) => d.id === idAlvo) ? idAlvo : null;
    }
    if (alvo === null) {
      const first = state.resumo.find((d) => !d.done && !d.started) || state.resumo.find((d) => !d.done) || state.resumo[0];
      alvo = first ? first.id : null;
    }
    if (alvo !== null) {
      await openDoc(alvo);
    } else if (state.resumo.length > 0) {
      await openDoc(0);
    }

   // Load metrics on startup (não bloqueia a UI)
   try { loadMetricas(); } catch (e) { console.error("loadMetricas falhou:", e); }
 }

/* ---------------- manual annotation UI ---------------- */

function setupManualAnnotationUI() {
  const manualContainer = $("#manual-annotation-container");
  if (!manualContainer) return;
  
  let html = `<div class="manual-annotation-section">`;
  html += `<h3>Adicionar Anotações Manuais</h3><p>Use este formulário para adicionar anotações manualmente quando o CSV está limpo.</p>`;
  
  for (const attr of MANUAL_ATTRS) {
    html += `
    <div class="attr-block manual">
      <div class="attr-head">
        <span class="dot d-${attr}"></span>
        <h3>${ATTR_LABEL[attr]}</h3>
      </div>
      <div class="manual-input">
        <textarea 
          id="manual-${attr}" 
          placeholder="Digite um valor por linha..."
          rows="3"
        ></textarea>
        <button id="save-manual-${attr}" class="btn">Salvar</button>
      </div>
    </div>`;
  }
  
  html += `</div>`;
  manualContainer.innerHTML = html;
}

function saveManualValues(attr, values) {
  fetch(`/api/atributos/${attr}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ values: values })
  }).then(r => r.json())
    .then(() => {
      console.log(`Salvos ${values.length} valores para ${attr}`);
      showNotification(`Salvos ${values.length} valores para ${ATTR_LABEL[attr]}`, "success");
    })
    .catch(err => {
      console.error("Erro ao salvar valores manuais:", err);
      showNotification("Erro ao salvar valores", "error");
    });
}

function loadManualValues() {
  fetch('/api/health')
    .then(r => r.json())
    .then(data => {
      if (data.status === "ok") {
        // Update manual annotation display with current values
        for (const attr of MANUAL_ATTRS) {
          const input = $(`#manual-${attr}`);
          if (input) {
            input.value = '';
          }
        }
      }
    })
    .catch(err => console.error("Erro ao carregar valores manuais:", err));
}

async function checkHealth() {
  try {
    const r = await fetch('/api/health');
    const data = await r.json();
    
    if (data.status === "ok") {
      console.log("Sistema saudável -", data.total_docs, "documentos no total");
      if (data.anotacoes_atributos > 0) {
        console.log("Valores manuais anotados:", data.anotacoes_atributos);
      }
    }
  } catch (err) {
    console.error("Erro ao verificar saúde do sistema:", err);
  }
}

function showNotification(message, type = "info") {
  const container = $(".notification-container");
  if (!container) return;
  
  const notification = document.createElement("div");
  notification.className = `notification ${type}`;
  notification.textContent = message;
  
  container.appendChild(notification);
  
  setTimeout(() => {
    notification.style.opacity = "0";
    setTimeout(() => {
      notification.remove();
    }, 300);
  }, 3000);
}

  document.addEventListener("keydown", (e) => {
    if ($("#view-validar").classList.contains("hidden")) return;
    const emInput = /INPUT|TEXTAREA/.test(document.activeElement.tagName);

    // Ctrl+Enter: alterna "concluido" e vai para a proxima pendente
    // (funciona mesmo com foco dentro de um input)
    if (e.ctrlKey && e.key === "Enter") {
      e.preventDefault();
      const novo = !state.anot.done;
      state.anot.done = novo;
      $("#chk-done").checked = novo;
      if (novo && !state.anot.verdicts) state.anot.verdicts = {};
      queueSave(); syncResumo(); renderLista();
      showNotification(novo ? "Doc concluído! Indo para o próximo pendente..." : "Concluído desmarcado");
      if (novo) setTimeout(nextPending, 150);
      return;
    }

    // Bloquear atalhos de navegação quando está digitando em input/textarea
    if (emInput) return;

    // Ctrl+<- / Ctrl+-> : volta/avanca um doc
    if (e.ctrlKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      e.preventDefault();
      openDoc(state.currentId + (e.key === "ArrowRight" ? 1 : -1));
      return;
    }
    if (e.key === "ArrowLeft" || e.key === "k") { e.preventDefault(); openDoc(state.currentId - 1); }
    else if (e.key === "ArrowRight" || e.key === "j") { e.preventDefault(); openDoc(state.currentId + 1); }
    else if (e.key === "p") nextPending();
    else if (e.key === "Enter") {
      e.preventDefault();
      state.anot.done = true;
      $("#chk-done").checked = true;
      if (!state.anot.verdicts) state.anot.verdicts = {};
      queueSave(); syncResumo(); renderLista();
      setTimeout(nextPending, 150);
    }
    else if (e.key === "d") { // desfaz "concluido" do doc atual
      e.preventDefault();
      state.anot.done = false;
      $("#chk-done").checked = false;
      queueSave(); syncResumo(); renderLista();
      showNotification("Concluído desmarcado");
    }
  });

function showView(name) {
  for (const v of ["validar", "lista", "grafo", "metricas"]) {
    $(`#view-${v}`).classList.toggle("hidden", v !== name);
    $(`#tab-${v}`).classList.toggle("active", v === name);
  }
  try { localStorage.setItem("tab", name); } catch (_) {}
  if (name === "grafo" && typeof window.ensureGrafo === "function") window.ensureGrafo();
  if (name === "metricas") loadMetricas();
}

function updateProgress() {
  const p = state.progresso;
  const pct = p.total ? (p.concluidos / p.total) * 100 : 0;
  $("#progress-fill").style.width = pct.toFixed(1) + "%";
  $("#progress-text").textContent = `${p.concluidos}/${p.total}`;
}

function nextPending() {
  const pend = state.resumo.find((d) => d.id > state.currentId && !d.done)
    || state.resumo.find((d) => !d.done);
  if (pend) openDoc(pend.id);
  else alert("Todos os documentos foram concluídos! 🎉".replace("🎉", ""));
}

/* ---------------- documento ---------------- */

async function openDoc(id) {
  if (id < 0 || id >= state.resumo.length) return;
  if (state.currentId !== null) await flushSave();
  const r = await fetch(`/api/doc/${id}`);
  const data = await r.json();
  state.currentId = id;
  state.doc = data.doc;
  state.anot = data.anot || {};
  state.anot.verdicts = state.anot.verdicts || {};
  state.anot.added = state.anot.added || {};
  state.anot.cargo_slots = state.anot.cargo_slots || {};
  // atualiza a URL sem recarregar (ex.: #doc-18) — sobrevive ao F5
  history.replaceState(null, "", `#doc-${id}`);
  renderDoc();
}

function renderDoc() {
  const d = state.doc;
  $("#doc-counter").textContent = `${d.id + 1} / ${state.resumo.length}`;
  $("#doc-jump").placeholder = String(d.id + 1);
  $("#doc-title").textContent = d.title;
  const u = $("#doc-url");
  u.textContent = d.url || "(sem url)";
  u.href = d.url || "#";
  $("#doc-date").textContent = d.date || "s/ data";
  $("#chk-done").checked = !!state.anot.done;
  $("#doc-note").value = state.anot.note || "";
  $("#save-status").textContent = "";
  renderChips();
  renderHighlights();
  const item = $(`.lista-item[data-id="${d.id}"]`);
  window.scrollTo({ top: 0 });
  $(".doc-text").scrollTop = 0;
}

function verdict(attr, idx) {
  const v = state.anot.verdicts[attr] || {};
  return v[String(idx)] || null;
}

function setVerdict(attr, idx, val) {
  const v = (state.anot.verdicts[attr] = state.anot.verdicts[attr] || {});
  const key = String(idx);
  if (v[key] === val) delete v[key];
  else v[key] = val;
  renderChips();
  renderHighlights();
  queueSave();
}

const SUPER = ["⁰","¹","²","³","⁴","⁵","⁶","⁷","⁸","⁹","¹⁰","¹¹","¹²","¹³","¹⁴","¹⁵","¹⁶","¹⁷","¹⁸","¹⁹","²⁰"];
function numSup(n) { return n < SUPER.length ? SUPER[n] : String(n); }
// monta o label do chip com a flag FP/FN separada do nome (só o nome é riscado)
function lbl(cls, name) {
  const flag = cls.includes("bad") ? `<span class="chip-flag fp">FP </span>` :
               cls.includes("added") ? `<span class="chip-flag fn">FN </span>` : "";
  return `${flag}<span class="label">${esc(name)}</span>`;
}

function renderChips() {
  const d = state.doc;
  for (const attr of ATTRS) {
    const box = $(`#chips-${attr}`);
    const items = d[attr] || [];
    const added = state.anot.added[attr] || [];
    const isEmptyStr = (v) => !v || !String(v).trim();
    box.innerHTML = "";

    if (!items.length && !added.length) {
      box.innerHTML = `<span class="counter">nenhum item extraído</span>`;
    }

    const bindVerdicts = (el, attr, i, v) => {
      el.onclick = (e) => {
        if (e.target.dataset.v) {
          e.stopPropagation();
          setVerdict(attr, i, e.target.dataset.v);
        } else {
          setVerdict(attr, i, v === "correct" ? "incorrect" : v === "incorrect" ? null : "correct");
        }
      };
      el.onmouseenter = () => highlightChip(attr, i, true);
      el.onmouseleave = () => highlightChip(attr, i, false);
    };

    if (attr === "cargo") {
      // Slots vazios ("") = cargo omitido pelo modelo. Itens em added.cargo
      // preenchem esses slots como FN; o mapa state.anot.cargo_slots
      // {indice_added -> indice_do_slot} ancora um FN num slot especifico
      // (via "N> cargo"). Sem ancora, os vazios sao consumidos em ordem.
      const emptyIdxs = [];
      items.forEach((it, i) => { if (isEmptyStr(it)) emptyIdxs.push(i); });
      const slotsMap = state.anot.cargo_slots || {};
      const usados = new Set();
      let porOrdem = 0;
      const renderAddedChipCargo = (j, i) => {
        const el = document.createElement("div");
        el.className = "chip added";
        el.dataset.attr = attr;
        el.dataset.added = j;
        el.title = "cargo faltante adicionado por voce (FN)";
        el.innerHTML =
          `<span class="chip-num added">${numSup(i + 1)}</span>` +
          `${lbl("chip added", added[j])}` +
          `<button class="mk" title="remover">\u2715</button>`;
        el.onclick = (e) => {
          if (e.target.tagName === "BUTTON") {
            state.anot.added.cargo.splice(j, 1);
            delete state.anot.cargo_slots[String(j)];
            reassoc(j);
            renderChips(); renderHighlights(); queueSave();
          }
        };
        box.appendChild(el);
        usados.add(j);
      };
      const reassoc = (jRem) => {
        const novoMap = {};
        for (const [k, slot] of Object.entries(state.anot.cargo_slots || {})) {
          const jn = Number(k);
          novoMap[String(jn > jRem ? jn - 1 : jn)] = slot;
        }
        state.anot.cargo_slots = novoMap;
      };

      items.forEach((it, i) => {
        if (isEmptyStr(it)) {
          // Coleta TODOS os cargo_slots para este slot (permite múltiplos cargos por pessoa)
          const js = [];
          for (const [k, slot] of Object.entries(slotsMap)) {
            const jn = Number(k);
            if (slot === i && !usados.has(jn) && jn < added.length) {
              js.push(jn);
            }
          }
          if (js.length > 0) {
            js.forEach((j) => {
              usados.add(j);
              renderAddedChipCargo(j, i);
            });
          } else {
            let jn = -1;
            while (porOrdem < added.length && (usados.has(porOrdem) || slotsMap[String(porOrdem)] !== undefined || !String(added[porOrdem]).trim())) porOrdem++;
            if (porOrdem < added.length) jn = porOrdem;
            if (jn !== -1) {
              usados.add(jn);
              porOrdem = Math.max(porOrdem, jn + 1);
              renderAddedChipCargo(jn, i);
            } else {
              const el = document.createElement("div");
              el.className = "chip empty-slot";
              el.title = "sem cargo extraido para esta pessoa";
              el.innerHTML = `<span class="label muted">\u2014 sem cargo</span>`;
              box.appendChild(el);
            }
          }
        } else {
          const v = verdict(attr, i);
          const cls = v === "correct" ? "chip ok" : v === "incorrect" ? "chip bad" : "chip";
          const el = document.createElement("div");
          el.className = cls;
          el.dataset.attr = attr;
          el.dataset.idx = i;
          el.title = "clique para alternar o estado";
          el.innerHTML =
            `<span class="chip-num">${numSup(i + 1)}</span>` +
            `${lbl(cls, it)}` +
            `<button class="mk a-ok" title="correto" data-v="correct">\u2713</button>` +
            `<button class="mk a-bad" title="incorreto" data-v="incorrect">\u2717</button>`;
          bindVerdicts(el, attr, i, v);
          box.appendChild(el);
        }
        // chips FN ancorados neste slot (via cargo_slots) — pega TODOS, não só o primeiro
        const jsAnc = [];
        for (const [k, slot] of Object.entries(slotsMap)) {
          const jn = Number(k);
          if (slot === i && !usados.has(jn) && jn < added.length) {
            jsAnc.push(jn);
          }
        }
        jsAnc.forEach((jAnc) => {
          usados.add(jAnc);
          const el = document.createElement("div");
          el.className = "chip added";
          el.dataset.attr = attr;
          el.dataset.added = jAnc;
          el.title = "cargo correto adquirido por voce (FN)";
          el.innerHTML =
            `<span class="chip-num added">${numSup(i + 1)}</span>` +
            `${lbl("chip added", added[jAnc])}` +
            `<button class="mk" title="remover">\u2715</button>`;
          el.onclick = (e) => {
            if (e.target.tagName === "BUTTON") {
              state.anot.added.cargo.splice(jAnc, 1);
              delete state.anot.cargo_slots[String(jAnc)];
              reassoc(jAnc);
              renderChips(); renderHighlights(); queueSave();
            }
          };
          box.appendChild(el);
        });
      });

      // cargos adicionados alem dos slots vazios/ancoros (pares com pessoas adicionadas)
      const restantes = [];
      for (let j = 0; j < added.length; j++) if (!usados.has(j)) restantes.push(j);
      restantes.forEach((j, ord) => {
        const nroNum = items.length + ord + 1;
        const el = document.createElement("div");
        el.className = "chip added";
        el.dataset.attr = attr;
        el.dataset.added = j;
        el.title = "cargo faltante adicionado por voce (FN)";
        el.innerHTML =
          `<span class="chip-num added">${numSup(nroNum)}</span>` +
          `${lbl("chip added", added[j])}` +
          `<button class="mk" title="remover">\u2715</button>`;
        el.onclick = (e) => {
          if (e.target.tagName === "BUTTON") {
            state.anot.added.cargo.splice(j, 1);
            delete state.anot.cargo_slots[String(j)];
            reassoc(j);
            renderChips(); renderHighlights(); queueSave();
          }
        };
        box.appendChild(el);
      });
    } else {
      items.forEach((it, i) => {
        const v = verdict(attr, i);
        const cls = v === "correct" ? "chip ok" : v === "incorrect" ? "chip bad" : "chip";
        const el = document.createElement("div");
        el.className = cls;
        el.dataset.attr = attr;
        el.dataset.idx = i;
        el.title = "clique para alternar o estado";
        const nro = (attr === "pessoas") ? `<span class="chip-num">${numSup(i + 1)}</span>` : "";
        el.innerHTML =
          `${nro}${lbl(cls, it)}` +
          `<button class="mk a-ok" title="correto" data-v="correct">✓</button>` +
          `<button class="mk a-bad" title="incorreto" data-v="incorrect">✗</button>`;
        bindVerdicts(el, attr, i, v);
        box.appendChild(el);
      });

      added.forEach((it, i) => {
        const nro = (attr === "pessoas") ? `<span class="chip-num added">${numSup(items.length + i + 1)}</span>` : "";
        const cls = "chip added";
        const el = document.createElement("div");
        el.className = cls;
        el.dataset.attr = attr;
        el.dataset.added = i;
        el.title = "item faltante adicionado por você (FN)";
        el.innerHTML = `${nro}${lbl(cls, it)}<button class="mk" title="remover">✕</button>`;
        el.onclick = (e) => {
          if (e.target.tagName === "BUTTON") {
            state.anot.added[attr].splice(i, 1);
            renderChips(); renderHighlights(); queueSave();
          }
        };
        box.appendChild(el);
      });
    }

    // contagem: slots vazios de cargo não entram como pendentes
    let nOk = 0, nBad = 0, nPend = 0;
    items.forEach((it, i) => {
      if (attr === "cargo" && isEmptyStr(it)) return;
      const v = verdict(attr, i);
      if (v === "correct") nOk++;
      else if (v === "incorrect") nBad++;
      else nPend++;
    });
    $(`#count-${attr}`).innerHTML =
      `<span class="badge-p">✓ ${nOk}</span> <span class="badge-p">✗ ${nBad}</span>` +
      (nPend ? ` <span class="badge-p">? ${nPend}</span>` : "") +
      (added.length ? ` <span class="badge-p">+${added.length}</span>` : "");
  }
}

function highlightChip(attr, idx, on) {
  $$(`mark[data-attr="${attr}"][data-idx="${idx}"]`).forEach((m) =>
    m.classList.toggle("hl-active", on));
}

/* ---------------- destaque no texto ---------------- */

function renderHighlights() {
  const d = state.doc;
  const textNorm = buildNormMap(d.text);
  const toks = tokenizeText(textNorm);
  const ranges = [];

  for (const attr of ATTRS) {
    (d[attr] || []).forEach((it, i) => {
      const v = verdict(attr, i);
      for (const r of itemMatchRanges(textNorm, toks, it)) {
        ranges.push({ ...r, attr, idx: i, bad: v === "incorrect" });
      }
    });
    (state.anot.added[attr] || []).forEach((it) => {
      for (const r of itemMatchRanges(textNorm, toks, it)) {
        ranges.push({ ...r, attr, idx: -1, bad: false });
      }
    });
  }

  ranges.sort((a, b) => a.s - b.s || b.e - a.e);
  const picked = [];
  let cursor = -1;
  for (const r of ranges) {
    if (r.s >= cursor) { picked.push(r); cursor = r.e; }
  }

  let html = "";
  let pos = 0;
  for (const r of picked) {
    html += esc(d.text.slice(pos, r.s));
    const cls = `hl hl-${r.attr}` + (r.bad ? " hl-bad" : "");
    const dataIdx = r.idx >= 0 ? ` data-attr="${r.attr}" data-idx="${r.idx}"` : ` data-attr="${r.attr}"`;
    html += `<mark class="${cls}"${dataIdx}>${esc(d.text.slice(r.s, r.e))}</mark>`;
    pos = r.e;
  }
  html += esc(d.text.slice(pos));
  $("#doc-text").innerHTML = html;
}

/* ---------------- salvamento ---------------- */

function queueSave() {
  $("#save-status").textContent = "…";
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(flushSave, 400);
}

async function flushSave() {
  clearTimeout(state.saveTimer);
  if (state.currentId === null || !state.anot) return;
  const payload = JSON.parse(JSON.stringify(state.anot));
  if (!payload.verdicts) payload.verdicts = {};
  if (!payload.added) payload.added = {};
  await fetch(`/api/doc/${state.currentId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).then((r) => r.json())
    .then((d) => { state.progresso = d.progresso; updateProgress(); $("#save-status").textContent = "salvo ✓"; });
}

function syncResumo() {
  const r = state.resumo[state.currentId];
  if (!r) return;
  r.done = !!state.anot.done;
  const v = state.anot.verdicts || {};
  r.verdicts = ATTRS.reduce((n, a) => n + Object.keys(v[a] || {}).length, 0);
  r.added = ATTRS.reduce((n, a) => n + ((state.anot.added || {})[a] || []).length, 0);
  r.note = !!state.anot.note;
  r.started = r.verdicts > 0 || r.added > 0 || r.note;
}

/* ---------------- lista ---------------- */

function renderLista() {
  const q = ($("#lista-busca").value || "").toLowerCase().trim();
  const grid = $("#lista-grid");
  grid.innerHTML = "";
  let shown = 0;
  for (const d of state.resumo) {
    if (q && !(d.title || "").toLowerCase().includes(q)) continue;
    shown++;
    const b = document.createElement("button");
    b.className = "lista-item" + (d.done ? " done" : d.started ? " started" : "");
    b.dataset.id = d.id;
    b.textContent = `${d.id + 1}. ${d.title}`;
    b.onclick = () => { showView("validar"); openDoc(d.id); };
    grid.appendChild(b);
  }
  $("#lista-info").textContent =
    `${shown} docs · ${state.progresso.concluidos} concluídos · ${state.progresso.em_andamento} em andamento`;
}

/* ---------------- métricas ---------------- */

async function loadMetricas() {
  if ($("#m-kind") && $("#m-kind").value === "grafo" && window.loadMetricasGrafo) {
    return window.loadMetricasGrafo();
  }
  const todos = $("#m-todos").checked ? "1" : "0";
  $("#metricas-out").innerHTML = "<div class='m-card'>Calculando…</div>";
  const r = await fetch(`/api/metrics?todos=${todos}`);
  const m = await r.json();

  const pct = (x) => (x * 100).toFixed(1) + "%";
  $("#m-scope").textContent = `${m.docs_avaliados}/${m.docs_totais} documentos avaliados` +
    (m.pendentes_itens ? ` · ${m.pendentes_itens} itens ainda pendentes` : "");

  let html = `<div class="m-card"><h3>Por atributo</h3><table class="m">
    <thead><tr><th>Atributo</th><th>TP</th><th>FP</th><th>FN</th><th>Precisão</th><th>Recall</th><th>F1</th><th>Docs exatos</th></tr></thead><tbody>`;
  for (const a of ATTRS) {
    const x = m.por_atributo[a];
    html += `<tr><td>${x.label}</td><td>${x.tp}</td><td>${x.fp}</td><td>${x.fn}</td>
      <td>${pct(x.precisao)}</td><td>${pct(x.recall)}</td><td><b>${pct(x.f1)}</b></td>
      <td>${pct(x.acuracia_doc_exato)}</td></tr>`;
  }
  html += `</tbody></table></div>`;

  html += `<div class="m-card"><h3>Geral</h3><table class="m">
    <thead><tr><th>Média</th><th>Precisão</th><th>Recall</th><th>F1</th></tr></thead><tbody>
    <tr><td>MICRO (soma TP/FP/FN)</td><td>${pct(m.micro.precisao)}</td><td>${pct(m.micro.recall)}</td><td><b>${pct(m.micro.f1)}</b></td></tr>
    <tr><td>MACRO (média dos atributos)</td><td>${pct(m.macro.precisao)}</td><td>${pct(m.macro.recall)}</td><td><b>${pct(m.macro.f1)}</b></td></tr>
    
    </tbody></table></div>`;

  html += `<div class="m-card"><h3>Erros (amostra)</h3><div class="err-cols">`;
  for (const a of ATTRS) {
    const x = m.por_atributo[a];
    html += `<div><h4>${x.label} — Falsos positivos (modelo errou): ${x.fp}</h4><ul class="err-list">` +
      (x.fp_items.map((s) => `<li>${esc(s)}</li>`).join("") || "<li>—</li>") +
      `</ul><h4 style="margin-top:8px">Falsos negativos (modelo não viu): ${x.fn}</h4><ul class="err-list">` +
      (x.fn_items.map((s) => `<li>${esc(s)}</li>`).join("") || "<li>—</li>") + `</ul></div>`;
  }
  html += `</div></div>`;

  $("#metricas-out").innerHTML = html;
}

init();
