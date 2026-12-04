#!/usr/bin/env python3
"""Servidor local da ferramenta de validacao de extracoes."""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

import metricas
import excluidos
import nome_norm
import chaves_estaveis

# =============================================================================
# AVISO CRÍTICO - NUNCA APAGAR ANOTAÇÕES MANUAIS SEM AUTORIZAÇÃO
# =============================================================================
# As anotações salvas em anotacoes.json são feitas manualmente pelo usuário
# através da interface de validação. Elas representam trabalho humano de correção
# das extrações do modelo LLM.
#
# NUNCA remova, limpe ou sobrescreva as chaves "docs" (anotações por documento)
# ou "atributos" de anotacoes.json sem autorização explícita do usuário.
#
# O sanitização de índices inválidos é feita automaticamente pelo app.py ao
# carregar cada documento (endpoint /api/doc/<int:doc_id>). Não é necessário
# apagar anotações antigas ao regenerar base_processada.json.
# =============================================================================

BASE = Path(__file__).resolve().parent
BASE_JSON = BASE / "base_processada.json"
ANOT_JSON = BASE / "anotacoes.json"
DATASETS = BASE.parent / "Datasets"
CLEAN_CSV = DATASETS / "DF_COMPANIES_CLEAN_clean.csv"
RAW_CSV = DATASETS / "DF_COMPANIES.csv"

app = Flask(__name__, static_folder="static", static_url_path="/static")
_lock = threading.RLock()


@app.after_request
def no_cache_static(resp):
    """Evita que o navegador sirva JS/CSS antigos no F5."""
    try:
        pth = request.path
    except RuntimeError:
        pth = ""
    if pth.endswith(("/app.js", "/style.css", "/grafo.js", "/grafo.css", "/vis-network.min.js", "/")) or pth == "/" or pth.endswith("/index.html"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


def atomic_write(path: Path, data: str):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_anot() -> dict:
    if ANOT_JSON.exists():
        return json.loads(ANOT_JSON.read_text(encoding="utf-8"))
    return {"docs": {}, "atributos": {}}


def load_atributos() -> dict:
    anot = load_anot()
    return anot.get("atributos", {})


def save_anot(anot: dict):
    with _lock:
        atomic_write(ANOT_JSON, json.dumps(anot, ensure_ascii=False, indent=1))


def remap_verdicts_por_itens(old_items, new_items, verdicts: dict):
    """Remapeia os índices dos veredictos após reescrita de uma lista extraída.

    Usa similaridade de texto (a mesma normalização de metricas.sim) com bônus
    para manter a mesma posição (edição in-place). Veredictos cujo item não
    tem correspondente razoável na nova lista são descartados — mesmo
    comportamento da sanitização automática do GET /api/doc/<id> — mas são
    listados no relatório retornado ao cliente.

    Chaves não numéricas são preservadas intactas.
    """
    novos, preservados, indices = {}, {}, {}
    removidos, mov = [], 0
    for k, v in verdicts.items():
        try:
            indices[int(k)] = (k, v)
        except (TypeError, ValueError):
            preservados[k] = v  # chave desconhecida: mantém
    claimed = set()
    for i in sorted(indices):
        k, v = indices[i]
        if i >= len(old_items):
            removidos.append({"index": i, "item": None, "verdict": v})
            continue
        best_j, best_s = None, 0.0
        for j in range(len(new_items)):
            if j in claimed:
                continue
            s = metricas.sim(str(old_items[i]), str(new_items[j]))
            if j == i:
                s = min(1.0, s + 0.1)  # mesma posição: preferir edição in-place
            if s > best_s:
                best_s, best_j = s, j
        if best_j is not None and best_s >= 0.6:
            novos[str(best_j)] = v
            claimed.add(best_j)
            mov += 1
        else:
            removidos.append({"index": i, "item": str(old_items[i]), "verdict": v})
    novos.update(preservados)
    return novos, {"movidos": mov, "removidos": removidos}


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/init")
def api_init():
    docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
    anot = load_anot().get("docs", {})
    resumo = []
    for d in docs:
        a = anot.get(str(d["id"])) or {}
        v = a.get("verdicts") if isinstance(a.get("verdicts"), dict) else {}
        n_julg = sum(len(x) for x in v.values() if isinstance(x, dict))
        added_a = a.get("added") if isinstance(a.get("added"), dict) else {}
        n_add = sum(
            len(added_a[k]) for k in ("empresas", "pessoas", "cargo", "municipios", "fraudes")
            if isinstance(added_a.get(k), list)
        )
        resumo.append({
            "id": d["id"],
            "title": d["title"],
            "done": bool(a.get("done")),
            "started": bool(a) and (n_julg > 0 or n_add > 0 or bool(a.get("note"))),
            "verdicts": n_julg,
            "added": n_add,
            "note": bool(a.get("note")),
        })
    return jsonify({"docs": resumo, "progresso": metricas.progresso()})


@app.get("/api/doc/<int:doc_id>")
def api_doc(doc_id: int):
    docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
    doc = next((d for d in docs if d["id"] == doc_id), None)
    if doc is None:
        return jsonify({"error": "id invalido"}), 404
    a = load_anot().get("docs", {}).get(str(doc_id), {})

    # =============================================================================
    # SANITIZAÇÃO SEGURA - Só remove veredictos com índices inválidos.
    # NUNCA apaga anotações inteiras de documentos aqui.
    # =============================================================================
    changed = False
    verdicts = a.get("verdicts") or {}
    for attr in ("empresas", "pessoas", "cargo", "municipios", "fraudes"):
        v = verdicts.get(attr) or {}
        if not isinstance(v, dict):
            continue
        items = doc.get(attr) or []
        max_idx = len(items)
        stale = []
        for k in list(v):
            try:
                ki = int(k)
            except (TypeError, ValueError):
                continue  # chave não numérica: preserva
            if ki >= max_idx:
                stale.append(k)
        if stale:
            for k in stale:
                del v[k]
            changed = True
    # Also drop added items whose index exceeds current doc items
    added = a.get("added") or {}
    for attr in ("empresas", "pessoas", "cargo", "municipios", "fraudes"):
        arr = added.get(attr) or []
        # added items are user-added (FN), keep them but ensure they exist
        added[attr] = arr
    if changed:
        a["verdicts"] = verdicts
        with _lock:
            anot = load_anot()
            anot.setdefault("docs", {})[str(doc_id)] = a
            save_anot(anot)

    return jsonify({"doc": doc, "anot": a})


@app.post("/api/doc/<int:doc_id>")
def api_save_doc(doc_id: int):
    """Salva as anotações para um documento específico."""
    payload = request.get_json(force=True)

    # Validate the payload structure
    if not isinstance(payload, dict):
        return jsonify({"error": "payload deve ser um objeto JSON"}), 400

    # Normaliza os campos que os leitores consomem (added/verdicts) sem
    # descartar chaves desconhecidas (ex.: cargo_slots, note, done).
    added_p = payload.get("added")
    if not isinstance(added_p, dict):
        payload["added"] = {}
    verdicts_p = payload.get("verdicts")
    if not isinstance(verdicts_p, dict):
        payload["verdicts"] = {}
    else:
        payload["verdicts"] = {k: v for k, v in verdicts_p.items() if isinstance(v, dict)}

    with _lock:
        anot = load_anot()
        anot.setdefault("docs", {})[str(doc_id)] = payload

        # Store attributes per-document to avoid cross-document contamination.
        # Espelha o payload: atributos que ficaram vazios são REMOVIDOS do
        # espelho (antes ficavam valores antigos para sempre).
        anot.setdefault("atributos", {})
        doc_attrs = anot["atributos"].setdefault(str(doc_id), {})
        added = payload.get("added") if isinstance(payload.get("added"), dict) else {}
        for attr in ["empresas", "pessoas", "cargo", "municipios", "fraudes"]:
            values = added.get(attr)
            values = [str(v) for v in values if str(v).strip()] if isinstance(values, list) else []
            if values:
                doc_attrs[attr] = values
            else:
                doc_attrs.pop(attr, None)
        if not doc_attrs:
            anot["atributos"].pop(str(doc_id), None)

        save_anot(anot)
    return jsonify({"ok": True, "progresso": metricas.progresso()})


@app.post("/api/doc/<int:doc_id>/attrs")
def api_doc_attrs(doc_id: int):
    """Atualiza atributos do próprio documento (ex.: cargo de uma pessoa).

    Veredictos já anotados são remapeados por similaridade de texto para os
    novos índices (edição in-place mantém a posição). Veredictos cujo item
    desapareceu são descartados e listados em "verdict_remap" na resposta.
    """
    payload = request.get_json(force=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "payload deve ser um objeto"}), 400
    permitidos = {"empresas", "pessoas", "cargo", "fraudes"}
    updates = {a: payload[a] for a in permitidos if a in payload}
    if not updates:
        return jsonify({"error": "nenhum atributo valido"}), 400
    for a, vals in updates.items():
        if not isinstance(vals, list):
            return jsonify({"error": f"{a} deve ser lista"}), 400
    with _lock:
        docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
        doc = next((d for d in docs if d["id"] == doc_id), None)
        if doc is None:
            return jsonify({"error": "documento nao encontrado"}), 404
        anot = load_anot()
        anot_doc = (anot.get("docs") or {}).get(str(doc_id))
        remap_report = {}
        for a, vals in updates.items():
            old_items = doc.get(a) or []
            new_items = [str(v) for v in vals]
            doc[a] = new_items
            if anot_doc:
                verdicts = (anot_doc.get("verdicts") or {}).get(a) or {}
                if isinstance(verdicts, dict) and verdicts:
                    novos, rep = remap_verdicts_por_itens(old_items, new_items, verdicts)
                    anot_doc.setdefault("verdicts", {})[a] = novos
                    remap_report[a] = rep
        atomic_write(BASE_JSON, json.dumps(docs, ensure_ascii=False, indent=1))
        if remap_report and anot_doc is not None:
            anot.setdefault("docs", {})[str(doc_id)] = anot_doc
            save_anot(anot)
    return jsonify({"ok": True, "verdict_remap": remap_report})


@app.delete("/api/doc/<int:doc_id>")
def api_delete_doc(doc_id: int):
    """Remove as anotações de um documento específico."""
    with _lock:
        anot = load_anot()
        if str(doc_id) in anot.get("docs", {}):
            del anot["docs"][str(doc_id)]
            anot.get("atributos", {}).pop(str(doc_id), None)
            save_anot(anot)
            return jsonify({"ok": True})
        else:
            return jsonify({"error": "documento nao encontrado"}), 404


@app.get("/api/metrics")
def api_metrics():
    todos = request.args.get("todos", "0")
    if todos not in ("0", "1"):
        return jsonify({"error": "todos deve ser 0 ou 1"}), 400
    return jsonify(metricas.compute_metrics(somente_concluidos=(todos != "1")))


@app.get("/api/atributos/<attr>")
def api_atributos(attr):
    """Retorna todos os valores anotados para um atributo (ex: pessoas).

    Estrutura canônica de "atributos" em anotacoes.json:
      "_manual":        {attr: [valores]}   (anotações manuais, sem doc_id)
      "<doc_id>":       {attr: [valores]}   (espelho do added de cada doc)
    Chaves planas legadas ({attr: [valores]}) são toleradas na leitura.
    """
    if attr not in ["empresas", "pessoas", "cargo", "municipios", "fraudes"]:
        return jsonify({"error": "atributo invalido"}), 404

    anot = load_anot()
    atributos_data = anot.get("atributos", {})

    values = set()
    for key, entry in atributos_data.items():
        if isinstance(entry, dict):
            vals = entry.get(attr)
            if isinstance(vals, list):
                values.update(str(v) for v in vals)
        elif key == attr and isinstance(entry, list):
            # legado: valores manuais gravados como chave plana
            values.update(str(v) for v in entry)

    return jsonify({
        "atributo": attr,
        "values": sorted(values),
        "count": len(values)
    })


@app.post("/api/atributos/<attr>")
def api_salva_atributo(attr):
    """Salva valores anotados para um atributo."""
    if attr not in ["empresas", "pessoas", "cargo", "municipios", "fraudes"]:
        return jsonify({"error": "atributo invalido"}), 404

    payload = request.get_json(force=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "payload deve ser um objeto"}), 400
    values = payload.get("values", [])
    if not isinstance(values, list):
        return jsonify({"error": "values deve ser uma lista"}), 400
    values = [str(v) for v in values if str(v).strip()]
    doc_id = payload.get("doc_id")

    with _lock:
        anot = load_anot()
        anot.setdefault("atributos", {})
        if doc_id is not None:
            key = str(doc_id)
            if key == "_manual":
                return jsonify({"error": "doc_id reservado"}), 400
            per_doc = anot["atributos"].setdefault(key, {})
            if values:
                per_doc[attr] = values
            else:
                per_doc.pop(attr, None)
                if not per_doc:
                    anot["atributos"].pop(key, None)
        else:
            # Anotações manuais (sem doc_id) ficam no bucket reservado
            # "_manual", no mesmo formato {attr: [valores]} dos docs.
            manual = anot["atributos"].setdefault("_manual", {})
            manual[attr] = values
        save_anot(anot)

    return jsonify({"ok": True})


@app.get("/api/export")
def api_export():
    """Exporta anotacoes + metricas num unico JSON."""
    payload = {
        "anotacoes": load_anot(),
        "metricas": metricas.compute_metrics(),
        "progresso": metricas.progresso(),
        "source_csv": str(CLEAN_CSV) if CLEAN_CSV.exists() else str(RAW_CSV)
    }
    resp = jsonify(payload)
    resp.headers["Content-Disposition"] = "attachment; filename=validacao_export.json"
    return resp


# =============================================================================
# GRAFO — editor visual de validação (caminho A/B do ajuste de rota)
# Ver Documentation/plan/AJUSTE_ROTA_VALIDACAO_GRAFO.md
# =============================================================================
GRAFO_BASE_JSON = BASE / "grafo_base.json"
GRAFO_BASE_KG_JSON = BASE / "grafo_base_kg.json"
ANOT_KG_JSON = BASE / "anotacoes_kg.json"
ANOT_KG_VAL_JSON = BASE / "anotacoes_kg_val.json"


def grafo_base_path(modo: str = "flat") -> Path:
    return GRAFO_BASE_KG_JSON if modo == "kg" else GRAFO_BASE_JSON


def anot_kg_path(modo: str = "flat") -> Path:
    return ANOT_KG_VAL_JSON if modo == "kg" else ANOT_KG_JSON


def kg_modo() -> str:
    """Extrai o modo passado via query string (?modo=kg|flat). Default: flat."""
    modo = (request.args.get("modo", "flat") if request else "flat") or "flat"
    return modo if modo in ("flat", "kg") else "flat"


def load_grafo_base(modo: str = "flat") -> dict | None:
    path = grafo_base_path(modo)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def load_anot_kg(modo: str = "flat") -> dict:
    path = anot_kg_path(modo)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"docs": {}}


def save_anot_kg(anot_kg: dict, modo: str = "flat"):
    with _lock:
        atomic_write(anot_kg_path(modo), json.dumps(anot_kg, ensure_ascii=False, indent=1))


# Predicados de aresta úteis no editor (vocabulário da ontologia fr_unificada.ttl)
PREDICATES = {
    "fr:atuouComo": "atuouComo (Pessoa → Role)",
    "fr:menciona": "menciona (Notícia → Entidade)",
    "fr:relataFraude": "relataFraude (Notícia → Fraude)",
    "fr:envolvePessoa": "envolvePessoa (Fraude → Pessoa)",
    "fr:envolveEmpresa": "envolveEmpresa (Fraude → Empresa)",
    "fr:envolveOrgao": "envolveOrgao (Fraude → Órgão Público)",
    "fr:ocorreEm": "ocorreEm (Fraude → Localidade)",
    "fr:tipoFraude": "tipoFraude (Fraude → TipoFraude)",
    "fr:relacionadaCom": "relacionadaCom (Pessoa → Pessoa|Empresa|Órgão)",
    "fr:socioDe": "socioDe (Pessoa → Empresa)",
    "fr:realizadaPor": "realizadaPor (Licitação → Órgão Público)",
    "fr:possuiModalidade": "possuiModalidade (Licitação → ModalidadeLicitação)",
}
NODE_CLASSES = {
    "fr:Pessoa": "Pessoa",
    "fr:Empresa": "Empresa",
    "fr:OrgaoPublico": "Órgão Público",
    "fr:Municipio": "Município",
    "fr:Localidade": "Localidade",
    "fr:Licitacao": "Licitação",
    "fr:Fraude": "Fraude",
    "fr:Role": "Role (Cargo)",
    "fr:Noticia": "Notícia",
}


def grafo_kg_sujo(anode: dict | None) -> dict:
    """Slice padrão de um doc em anotacoes_kg (nunca retorna None)."""
    a = (anode or {}) if isinstance(anode, dict) else {}
    return {
        "verdicts_nodes": a.get("verdicts_nodes") if isinstance(a.get("verdicts_nodes"), dict) else {},
        "verdicts_edges": a.get("verdicts_edges") if isinstance(a.get("verdicts_edges"), dict) else {},
        "added_nodes": a.get("added_nodes") if isinstance(a.get("added_nodes"), list) else [],
        "added_edges": a.get("added_edges") if isinstance(a.get("added_edges"), list) else [],
        "overrides": a.get("overrides") if isinstance(a.get("overrides"), dict) else {},
        "note": a.get("note") if isinstance(a.get("note"), str) else "",
        "done": bool(a.get("done")),
    }


def apply_overrides(nodes: list, overrides: dict):
    """Aplica overrides de rótulos/atributos sobre nós BASE (IDs estáveis)."""
    if not overrides:
        return nodes
    for n in nodes:
        ov = overrides.get(n.get("id"))
        if not isinstance(ov, dict):
            continue
        for k in ("label", "cargo", "tipoFraude", "statusPessoa", "mencaoOriginal", "nomeNormalizado", "trechoOrigem"):
            if k in ov and isinstance(ov[k], str) and ov[k].strip():
                n[k] = ov[k].strip()
    return nodes


def apply_edge_overrides(edges: list, overrides: dict):
    """Aplica overrides de aresta (tipoRelacao) sobre arestas BASE (IDs estáveis)."""
    if not overrides:
        return edges
    for e in edges:
        ov = overrides.get(e.get("id"))
        if not isinstance(ov, dict):
            continue
        v = ov.get("tipoRelacao")
        if isinstance(v, str) and v.strip():
            e["tipoRelacao"] = v.strip()
    return edges


def merge_grafo(grafo_doc: dict, anot_slice: dict) -> dict:
    """Mescla base gerada + anotação humana (FN + overrides) para render."""
    nodes = [dict(n) for n in grafo_doc.get("nodes", [])]
    edges = [dict(e) for e in grafo_doc.get("edges", [])]
    nodes = apply_overrides(nodes, anot_slice["overrides"])
    edges = apply_edge_overrides(edges, anot_slice["overrides"])
    ids = {n["id"] for n in nodes}
    # FN (adicionados pelo validador) — nunca colidem com o base
    for n in anot_slice["added_nodes"]:
        if isinstance(n, dict) and n.get("id"):
            nodes.append(n)
            ids.add(n["id"])
    for e in anot_slice["added_edges"]:
        if isinstance(e, dict) and e.get("id"):
            edges.append(e)
    return {
        "id": grafo_doc.get("id"),
        "titulo": grafo_doc.get("titulo"),
        "url": grafo_doc.get("url"),
        "date": grafo_doc.get("date"),
        "text": grafo_doc.get("text", ""),
        "turtle": grafo_doc.get("turtle", ""),
        "nodes": nodes,
        "edges": edges,
    }


TURTLE_PREFIXES = """@prefix fr: <http://example.org/ceos/fraude#> .
@prefix ex: <http://example.org/ceos/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""
TURTLE_MAP = {
    "fr:mencaoOriginal": "mencaoOriginal", "fr:nomeNormalizado": "nomeNormalizado",
    "fr:cargo": "cargo", "fr:tipoFraude": "tipoFraude", "fr:statusPessoa": "statusPessoa",
    "fr:trechoOrigem": "trechoOrigem",
}


def fr_term_vocab(v):
    """Valores de vocabulário: aceita 'fr:X' do override e 'X' cru do base."""
    s = str(v).strip()
    return s if s.startswith("fr:") else f"fr:{s}"


def grafo_para_turtle(doc: dict):
    """Sintetiza Turtle a partir do grafo (flat mode; a KG usa o Turtle cru)."""
    import re
    def short(iri: str):
        iri = str(iri or "")
        # aceita "ex:foo" e "http://example.org/ceos/foo" (prefixo e IRI completo)
        if iri.startswith("ex:"):
            return iri[3:]
        m = re.match(r"^http://example.org/ceos/(.+)$", iri)
        return m.group(1) if m else iri
    by_id = {n["id"]: n for n in doc["nodes"]}
    lines = [TURTLE_PREFIXES]
    for n in doc["nodes"]:
        iri = n.get("iri")
        if not iri:
            continue
        s = f"ex:{short(iri)}"
        local = n["type"].split(":")[-1]
        triples = [f"a fr:{local}"]
        if n.get("mencaoOriginal"):
            triples.append(f'fr:mencaoOriginal "{n["mencaoOriginal"]}"')
        if n.get("nomeNormalizado"):
            triples.append(f'fr:nomeNormalizado "{n["nomeNormalizado"]}"')
        if n.get("cargo"):
            triples.append(f'fr:cargo "{n["cargo"]}"')
        if n.get("tipoFraude"):
            triples.append(f'fr:tipoFraude {fr_term_vocab(n["tipoFraude"])}')
        if n.get("statusPessoa"):
            triples.append(f'fr:statusPessoa {fr_term_vocab(n["statusPessoa"])}')
        if n.get("trechoOrigem"):
            triples.append(f'fr:trechoOrigem "{n["trechoOrigem"]}"')
        # arestas que partem deste nó
        for e in doc["edges"]:
            if e["s"] != n["id"]:
                continue
            target = by_id.get(e["o"])
            if not target or not target.get("iri"):
                continue
            triples.append(f'{e["p"]} ex:{short(target["iri"])}')
            if e.get("p") == "fr:relacionadaCom" and e.get("tipoRelacao"):
                triples.append(f'fr:tipoRelacao "{e["tipoRelacao"]}"')
        lines.append(f"{s} {' ;\n    '.join(triples)} .\n")
    return "".join(lines)


@app.get("/api/grafo/init")
def api_grafo_init():
    modo = kg_modo()
    base = load_grafo_base(modo)
    if base is None:
        missing = "grafo_base_kg.json não existe — rode: python3 scripts/kg_para_grafojson.py" if modo == "kg" else "grafo_base.json não existe — rode: python3 scripts/grafo_preparar.py"
        return jsonify({"error": missing}), 404
    kg = load_anot_kg(modo).get("docs", {})
    docs = []
    concluidos = 0
    em_andamento = 0
    for d in base["docs"].values():
        a = kg.get(str(d["id"])) or {}
        n_julg, n_add = chaves_estaveis.counts(a)
        done = bool(a.get("done"))
        if done:
            concluidos += 1
        elif n_julg > 0 or n_add > 0 or a.get("note") or a.get("overrides"):
            em_andamento += 1
        docs.append({
            "id": d["id"],
            "title": d["titulo"],
            "url": d.get("url", ""),
            "done": done,
            "started": (n_julg > 0 or n_add > 0 or bool(a.get("note")) or bool(a.get("overrides"))),
            "verdicts": n_julg,
            "added": n_add,
            "note": bool(a.get("note")),
        })
    return jsonify({
        "docs": docs,
        "progresso": {"total": len(docs), "concluidos": concluidos, "em_andamento": em_andamento},
    })


@app.get("/api/grafo/doc/<int:doc_id>")
def api_grafo_doc(doc_id: int):
    modo = kg_modo()
    base = load_grafo_base(modo)
    if base is None:
        missing = "grafo_base_kg.json não existe — rode: python3 scripts/kg_para_grafojson.py" if modo == "kg" else "grafo_base.json não existe — rode: python3 scripts/grafo_preparar.py"
        return jsonify({"error": missing}), 404
    doc = base["docs"].get(str(doc_id))
    if doc is None:
        return jsonify({"error": "documento nao encontrado"}), 404
    kg = load_anot_kg(modo).get("docs", {}).get(str(doc_id), {})
    anot = grafo_kg_sujo(chaves_estaveis.resolve_anot(kg, doc))
    doc = merge_grafo(doc, anot)
    # turtle: cru se a fonte KG o tem; senão sintetiza do modelo
    if not doc.get("turtle"):
        doc["turtle"] = grafo_para_turtle(doc)
    return jsonify({
        "doc": doc,
        "anot": anot,
        "predicados": PREDICATES,
        "classes": NODE_CLASSES,
    })


@app.post("/api/grafo/doc/<int:doc_id>")
def api_grafo_save_doc(doc_id: int):
    payload = request.get_json(force=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "payload deve ser um objeto JSON"}), 400

    modo = kg_modo()
    base = load_grafo_base(modo)
    if base is None:
        return jsonify({"error": ("grafo_base_kg.json" if modo == "kg" else "grafo_base.json") + " não existe"}), 404
    if str(doc_id) not in base["docs"]:
        return jsonify({"error": "documento nao encontrado"}), 404
    grafo_doc = base["docs"][str(doc_id)]
    base_ids = {n["id"] for n in grafo_doc.get("nodes", [])} | {e["id"] for e in grafo_doc.get("edges", [])}

    # --- normaliza veredictos (mantém chaves desconhecidas — nunca apaga trabalho humano) ---
    verdicts_nodes = payload.get("verdicts_nodes") if isinstance(payload.get("verdicts_nodes"), dict) else {}
    verdicts_edges = payload.get("verdicts_edges") if isinstance(payload.get("verdicts_edges"), dict) else {}
    verdicts_nodes = {str(k): str(v) for k, v in verdicts_nodes.items() if v in ("correct", "incorrect")}
    verdicts_edges = {str(k): str(v) for k, v in verdicts_edges.items() if v in ("correct", "incorrect")}

    # --- FN: nós e arestas adicionados pelo validador ---
    added_nodes = payload.get("added_nodes") if isinstance(payload.get("added_nodes"), list) else []
    added_edges = payload.get("added_edges") if isinstance(payload.get("added_edges"), list) else []
    norm_nodes, norm_edges = [], []
    fn_ids_nodes = set()
    for n in added_nodes:
        if not isinstance(n, dict) or not n.get("id") or n.get("type") not in NODE_CLASSES:
            continue
        nn = dict(n)
        nn["origin"] = "fn"
        nn["label"] = str(nn.get("label") or nn.get("cargo") or nn.get("id"))[:200]
        # convenção única de nomeNormalizado ([A-Z0-9_]) — o browser pode enviar valor antigo
        nn["nomeNormalizado"] = (
            nome_norm.canonical_nome_normalizado(nn.get("nomeNormalizado"))
            or nome_norm.canonical_nome_normalizado(nn["label"])
        )
        fn_ids_nodes.add(nn["id"])
        norm_nodes.append(nn)
    for e in added_edges:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        if e.get("p") not in PREDICATES:
            continue
        s, o = str(e.get("s") or ""), str(e.get("o") or "")
        if not s or not o:
            continue
        ne = dict(e)
        ne["origin"] = "fn"
        norm_edges.append(ne)

    # --- overrides (edições sobre IDs estáveis do base) ---
    overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {}
    norm_over = {}
    for nid, ov in overrides.items():
        if not isinstance(ov, dict) or nid not in base_ids:
            continue
        clean = {}
        for k, v in ov.items():
            if not isinstance(v, str) or not v.strip():
                continue
            if k in ("label", "cargo", "tipoFraude", "statusPessoa", "mencaoOriginal", "tipoRelacao"):
                clean[k] = v.strip()[:200]
            elif k == "nomeNormalizado":
                clean[k] = nome_norm.canonical_nome_normalizado(v)[:200]
            elif k == "trechoOrigem":
                clean[k] = v.strip()[:2000]
        if clean:
            norm_over[nid] = clean

    note = payload.get("note") if isinstance(payload.get("note"), str) else ""
    done = bool(payload.get("done"))

    with _lock:
        anot_kg = load_anot_kg(modo)
        anterior = (anot_kg.get("docs", {}).get(str(doc_id)) or {})

        # Payload obsoleto (aba aberta sobre uma versão antiga do base): se veio
        # algum veredicto/override com id que não existe no doc atual, completamos
        # com a anotação estável anterior em vez de perder trabalho humano.
        post_keys = set(verdicts_nodes) | set(verdicts_edges) | set(norm_over)
        conhecidas = base_ids | fn_ids_nodes | {e["id"] for e in norm_edges}
        if anterior.get("estavel") and (post_keys - conhecidas):
            prev = chaves_estaveis.resolve_anot(anterior, grafo_doc)
            for k, v in prev["verdicts_nodes"].items():
                verdicts_nodes.setdefault(k, v)
            for k, v in prev["verdicts_edges"].items():
                verdicts_edges.setdefault(k, v)
            for k, v in prev["overrides"].items():
                norm_over.setdefault(k, v)

        # schema v2: grava IDs atuais (compat) + chaves estáveis (IRI/tripla).
        # Assim uma futura regeneração do base não perde o trabalho humano.
        anot_resolvida = {
            "verdicts_nodes": verdicts_nodes,
            "verdicts_edges": verdicts_edges,
            "added_nodes": norm_nodes,
            "added_edges": norm_edges,
            "overrides": norm_over,
            "note": note,
            "done": done,
        }
        anot_persist = chaves_estaveis.stabilize_anot(anot_resolvida, grafo_doc)

        # preserva órfãos de salvamentos anteriores (nunca apaga trabalho humano)
        orf_ant = anterior.get("orfaos") if isinstance(anterior.get("orfaos"), dict) else {}
        if orf_ant:
            orf = dict(anot_persist.get("orfaos") or {})
            for sec in ("verdicts_nodes", "verdicts_edges", "overrides"):
                merged = dict(orf_ant.get(sec) or {})
                merged.update(orf.get(sec) or {})
                if merged:
                    orf[sec] = merged
            if orf:
                anot_persist["orfaos"] = orf
        anot_kg.setdefault("docs", {})[str(doc_id)] = anot_persist
        anot_kg["schema"] = 2
        try:
            anot_kg["base_arquivo"] = grafo_base_path(modo).name
            anot_kg["base_sha256"] = chaves_estaveis.sha256_arquivo(grafo_base_path(modo))
        except Exception:
            pass
        save_anot_kg(anot_kg, modo)

    kg = load_anot_kg(modo).get("docs", {})
    concluidos = sum(1 for a in kg.values() if a.get("done"))
    return jsonify({"ok": True, "progresso": {
        "total": len(base["docs"]),
        "concluidos": concluidos,
        "em_andamento": len(kg) - concluidos,
    }})


@app.get("/api/grafo/metrics")
def api_grafo_metrics():
    import metricas_kg
    todos = request.args.get("todos", "0")
    if todos not in ("0", "1"):
        return jsonify({"error": "todos deve ser 0 ou 1"}), 400
    modo = kg_modo()
    return jsonify(metricas_kg.compute_metrics(somente_concluidos=(todos != "1"),
                                                 base_path=grafo_base_path(modo),
                                                 anot_path=anot_kg_path(modo)))


@app.get("/api/grafo/export")
def api_grafo_export():
    """Gera Turtle do grafo validado (docs concluídos) e devolve como attachment."""
    sys.path.insert(0, str(BASE.parent / "scripts"))
    import grafo_export_turtle as gexport
    modo = kg_modo()
    txt, stats = gexport.generate_export(todos=False,
                                          base_path=grafo_base_path(modo),
                                          anot_path=anot_kg_path(modo))
    resp = Response(
        txt,
        mimetype="text/turtle; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=grafo_validado.ttl"},
    )
    return resp


@app.get("/api/grafo/excluidas")
def api_grafo_excluidas():
    return jsonify(excluidos.load_exclusions())


@app.post("/api/grafo/excluidas/toggle")
def api_grafo_excluidas_toggle():
    payload = request.get_json(force=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "payload deve ser um objeto JSON"}), 400
    url = str(payload.get("url") or "").strip()
    if not url:
        return jsonify({"error": "url obrigatória"}), 400
    try:
        doc_id = int(payload.get("id"))
    except (TypeError, ValueError):
        doc_id = payload.get("id")
    title = str(payload.get("title") or "")[:300]
    excluido = bool(payload.get("excluido"))
    data = excluidos.toggle_doc(doc_id, url, title, excluido)
    return jsonify(data)


@app.get("/api/health")
def api_health():
    """Verifica se o sistema está funcionando corretamente."""
    try:
        # Check if base data exists
        docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
        
        # Check if annotations file exists
        anot_exists = ANOT_JSON.exists()
        
        # Check the structure of annotations
        if anot_exists:
            anot_data = json.loads(ANOT_JSON.read_text(encoding="utf-8"))
            docs_count = len(anot_data.get("docs", {}))
            atributos_count = len(anot_data.get("atributos", {}))
        else:
            docs_count = 0
            atributos_count = 0
        
        return jsonify({
            "status": "ok",
            "total_docs": len(docs),
            "anotacoes_docs": docs_count,
            "anotacoes_atributos": atributos_count,
            "base_file": str(BASE_JSON),
            "clean_csv": str(CLEAN_CSV) if CLEAN_CSV.exists() else None,
            "raw_csv": str(RAW_CSV)
        })
    except Exception as e:
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500


if __name__ == "__main__":
    if not BASE_JSON.exists():
        raise SystemExit("Rode antes: python3 preparar_dados.py")
    print("Ferramenta de validacao:")
    print("  Local:      http://127.0.0.1:5000")
    print("  Via SSH/IP: http://150.162.57.143:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
