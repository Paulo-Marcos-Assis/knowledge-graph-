"""Chaves estáveis para as anotações do editor de grafo (schema v2).

Motivo
------
Os IDs do grafo são posicionais:
    nó     -> n:<doc>:<tipo>:<seq>
    aresta -> e:<doc>:<seq>
Toda regeneração de `grafo_base_kg.json` (re-extração, normalização, reordenação)
pode trocar/reusar esses IDs. Como os veredictos humanos eram indexados por ID,
o trabalho passava a apontar para outro elemento — ou sumia — sem erro visível.

Solução
-------
Ancorar cada anotação numa identidade que não depende da posição:

    nó     -> "iri:<IRI>"                  (ou "id:<fn-id>" para nós FN)
    aresta -> "tri:<predicado>|iri:<s>|iri:<o>"

O arquivo passa a guardar, além das chaves legadas (IDs do base atual, para
compatibilidade com métricas/export legados), a seção `estavel` (fonte de
verdade). No load resolvemos `estavel` -> IDs atuais; no save gravamos as duas
formas. Regenerar o base deixa de destruir a anotação.

Formato no arquivo (por doc):
    {
      "verdicts_nodes": {"n:703:fraude:4": "incorrect"},   # legado (IDs atuais)
      "verdicts_edges": {"e:703:0": "correct"},
      "overrides": {...},
      "added_nodes": [...], "added_edges": [...],
      "note": "...", "done": true,
      "estavel": {
        "verdicts_nodes": {"iri:http://example.org/ceos/Fraude_X": "incorrect"},
        "verdicts_edges": {"tri:fr:relacionadaCom|iri:...|iri:...": "correct"},
        "overrides": {"iri:...": {...}}
      },
      "orfaos": {   # chaves recebidas que não existem no base (nunca apagadas)
        "verdicts_nodes": {"n:xxx": "correct"}, ...
      }
    }
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

NODE_IRI = "iri:"
NODE_ID = "id:"
EDGE_TRI = "tri:"


def sha256_arquivo(path) -> str:
    """SHA-256 do arquivo do base (identifica a versão usada na anotação)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def node_key(node: dict | None) -> str:
    """Chave estável de um nó: IRI quando existe; senão o próprio id (FN)."""
    if not isinstance(node, dict):
        return NODE_ID + str(node)
    iri = node.get("iri")
    if iri:
        return NODE_IRI + str(iri)
    return NODE_ID + str(node.get("id"))


def edge_key(edge: dict, by_id: dict) -> str:
    """Chave estável de uma aresta: predicado + chaves das pontas."""
    s = by_id.get(edge.get("s"))
    o = by_id.get(edge.get("o"))
    sk = node_key(s) if s else NODE_ID + str(edge.get("s"))
    ok = node_key(o) if o else NODE_ID + str(edge.get("o"))
    return f"{EDGE_TRI}{edge.get('p')}|{sk}|{ok}"


def _indexes(doc: dict):
    nodes = doc.get("nodes") or []
    edges = doc.get("edges") or []
    by_id = {n["id"]: n for n in nodes if isinstance(n, dict) and n.get("id")}
    node_by_key = {}
    for n in by_id.values():
        node_by_key.setdefault(node_key(n), n["id"])
    edge_by_key = {}
    edge_by_id = {}
    for e in edges:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        edge_by_id[e["id"]] = e
        edge_by_key.setdefault(edge_key(e, by_id), e["id"])
    return by_id, node_by_key, edge_by_key, edge_by_id


def _empty() -> dict:
    return {"verdicts_nodes": {}, "verdicts_edges": {}, "added_nodes": [],
            "added_edges": [], "overrides": {}, "note": "", "done": False}


def resolve_anot(anot: dict | None, doc: dict) -> dict:
    """Converte chaves estáveis/legadas da anotação nos IDs atuais do doc.

    - Se existir `estavel` (schema v2), ela manda.
    - Senão, usa as chaves legadas que ainda existem no base atual (compat).
    - Nós/arestas FN são preservados; pontas FN de arestas são reancoradas por
      `s_key`/`o_key` quando presentes.
    - Chaves que não puderem ser resolvidas são ignoradas no render (mas ficam
      preservadas no arquivo em `orfaos`).
    """
    a = anot if isinstance(anot, dict) else {}
    by_id, node_by_key, edge_by_key, edge_by_id = _indexes(doc)
    fn_nodes = {n.get("id"): n for n in (a.get("added_nodes") or [])
                if isinstance(n, dict) and n.get("id")}
    fn_edges = {e.get("id"): e for e in (a.get("added_edges") or [])
                if isinstance(e, dict) and e.get("id")}
    fn_edge_ids = set(fn_edges)
    fn_node_ids = set(fn_nodes)

    def rnode(k):
        if k in node_by_key:
            return node_by_key[k]
        if k in fn_node_ids:
            return k
        if k in by_id:  # chave legada por id
            return k
        return None

    def redge(k):
        if k in edge_by_key:
            return edge_by_key[k]
        if k in fn_edge_ids:
            return k
        if k in edge_by_id:  # chave legada por id
            return k
        return None

    est = a.get("estavel") if isinstance(a.get("estavel"), dict) else None
    src_vn = est.get("verdicts_nodes", {}) if est else a.get("verdicts_nodes", {})
    src_ve = est.get("verdicts_edges", {}) if est else a.get("verdicts_edges", {})
    src_ov = est.get("overrides", {}) if est else a.get("overrides", {})

    out = _empty()
    for k, v in (src_vn or {}).items():
        tgt = rnode(k)
        if tgt and v in ("correct", "incorrect"):
            out["verdicts_nodes"][tgt] = v
    for k, v in (src_ve or {}).items():
        tgt = redge(k)
        if tgt and v in ("correct", "incorrect"):
            out["verdicts_edges"][tgt] = v
    for k, v in (src_ov or {}).items():
        # overrides podem ser de nó (iri:/id:) ou de aresta (tri:/id legado)
        tgt = rnode(k) or redge(k)
        if tgt and isinstance(v, dict):
            out["overrides"][tgt] = v

    # FN: nós como estão; arestas com pontas reancoradas quando houver *_key
    out["added_nodes"] = [dict(n) for n in fn_nodes.values()]
    for e in fn_edges.values():
        ne = dict(e)
        if ne.get("s_key"):
            ne["s"] = rnode(ne["s_key"]) or ne.get("s")
        if ne.get("o_key"):
            ne["o"] = rnode(ne["o_key"]) or ne.get("o")
        out["added_edges"].append(ne)

    out["note"] = a.get("note") if isinstance(a.get("note"), str) else ""
    out["done"] = bool(a.get("done"))
    return out


def stabilize_anot(anot: dict | None, doc: dict) -> dict:
    """Grava a anotação em IDs atuais (legado) + chaves estáveis (`estavel`).

    Nunca descarta chaves desconhecidas: elas vão para `orfaos` para permitir
    recuperação manual. Cria também `s_key`/`o_key` nas arestas FN.
    """
    a = anot if isinstance(anot, dict) else {}
    by_id, node_by_key, edge_by_key, edge_by_id = _indexes(doc)
    fn_nodes = [dict(n) for n in (a.get("added_nodes") or [])
                if isinstance(n, dict) and n.get("id")]
    fn_edges = [dict(e) for e in (a.get("added_edges") or [])
                if isinstance(e, dict) and e.get("id")]
    fn_node_ids = {n["id"] for n in fn_nodes}
    fn_edge_by_id = {e["id"]: e for e in fn_edges}

    def node_key_for(nid):
        if nid in by_id:
            return node_key(by_id[nid])
        if nid in fn_node_ids:
            return NODE_ID + str(nid)
        return None

    def edge_key_for(eid):
        if eid in edge_by_id:
            return edge_key(edge_by_id[eid], by_id)
        if eid in fn_edge_by_id:
            return edge_key(fn_edge_by_id[eid], by_id)
        return None

    est_vn, est_ve, est_ov = {}, {}, {}
    orf_vn, orf_ve, orf_ov = {}, {}, {}

    vn = a.get("verdicts_nodes") or {}
    for k, v in vn.items():
        if v not in ("correct", "incorrect"):
            continue
        sk = node_key_for(k)
        if sk:
            est_vn[sk] = v
        else:
            orf_vn[str(k)] = v

    ve = a.get("verdicts_edges") or {}
    for k, v in ve.items():
        if v not in ("correct", "incorrect"):
            continue
        sk = edge_key_for(k)
        if sk:
            est_ve[sk] = v
        else:
            orf_ve[str(k)] = v

    ov = a.get("overrides") or {}
    for k, v in ov.items():
        if not isinstance(v, dict):
            continue
        sk = node_key_for(k) or edge_key_for(k)
        if sk:
            est_ov[sk] = v
        else:
            orf_ov[str(k)] = v

    # arestas FN ganham s_key/o_key para sobreviver a regenerações
    for e in fn_edges:
        s = e.get("s")
        o = e.get("o")
        if s is not None:
            e["s_key"] = s if str(s).startswith((NODE_IRI, NODE_ID)) else (node_key_for(s) or NODE_ID + str(s))
        if o is not None:
            e["o_key"] = o if str(o).startswith((NODE_IRI, NODE_ID)) else (node_key_for(o) or NODE_ID + str(o))

    out = {
        "verdicts_nodes": {k: v for k, v in vn.items() if v in ("correct", "incorrect")},
        "verdicts_edges": {k: v for k, v in ve.items() if v in ("correct", "incorrect")},
        "added_nodes": fn_nodes,
        "added_edges": fn_edges,
        "overrides": {k: v for k, v in ov.items() if isinstance(v, dict)},
        "note": a.get("note") if isinstance(a.get("note"), str) else "",
        "done": bool(a.get("done")),
        "estavel": {
            "verdicts_nodes": est_vn,
            "verdicts_edges": est_ve,
            "overrides": est_ov,
        },
    }
    if orf_vn or orf_ve or orf_ov:
        out["orfaos"] = {"verdicts_nodes": orf_vn, "verdicts_edges": orf_ve,
                         "overrides": orf_ov}
    return out


def counts(anot: dict | None) -> tuple[int, int]:
    """(nº de veredictos nó+aresta, nº de itens FN) para a listagem de docs."""
    a = anot if isinstance(anot, dict) else {}
    est = a.get("estavel") if isinstance(a.get("estavel"), dict) else None
    vn = est.get("verdicts_nodes", {}) if est else (a.get("verdicts_nodes") or {})
    ve = est.get("verdicts_edges", {}) if est else (a.get("verdicts_edges") or {})
    n_julg = len(vn) + len(ve)
    n_add = len(a.get("added_nodes") or []) + len(a.get("added_edges") or [])
    return n_julg, n_add
