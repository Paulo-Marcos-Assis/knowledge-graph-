#!/usr/bin/env python3
"""Conversor base_processada.json → grafo_base.json + migração anotacoes.json → anotacoes_kg.json.

Uso:
    python3 scripts/grafo_preparar.py            # converte e migra (o que puder)
    python3 scripts/grafo_preparar.py --so-checar  # dry-run: só imprime o relatório
    python3 scripts/grafo_preparar.py --force      # permite sobrescrever anotacoes_kg.json existente

NUNCA escreve em: anotacoes.json, base_processada.json (só leitura).
anotações em grafo vivem em validacao/anotacoes_kg.json (trabalho humano).
Grafo base é regenerável (validacao/grafo_base.json).
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
VAL = BASE_DIR / "validacao"
BASE_JSON = VAL / "base_processada.json"
ANOT_JSON = VAL / "anotacoes.json"
GRAFO_BASE = VAL / "grafo_base.json"
ANOT_KG = VAL / "anotacoes_kg.json"
RELATORIO = VAL / "grafo_migracao_relatorio.json"

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# Normalização / IRIs (mesma convenção do linkage: MAIÚSCULAS, sem acento)
# ---------------------------------------------------------------------------

LEGAL_SUFFIX = re.compile(
    r"\b(ltda|s\.?a\.?|eireli|me|epp|sa|s/a|cm|ltda eireli)\b", re.I)


def norm_up(s: str) -> str:
    """Uppercase, sem acentos, sem pontuação, espaços colapsados."""
    s = unicodedata.normalize("NFD", str(s))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.upper()
    s = LEGAL_SUFFIX.sub(" ", s)
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def iri(classe: str, nome_normalizado: str) -> str:
    corpo = re.sub(r"[^A-Z0-9]+", "_", nome_normalizado).strip("_") or "SEM_NOME"
    return f"ex:{classe}_{corpo}"


def doc_hash(url: str) -> str:
    return hashlib.md5((url or "").encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Heurística de tipoFraude (rótulos livres → vocabulário controlado)
# ---------------------------------------------------------------------------

FRAUDE_RULES = [
    ("direcion", "fr:DirecionamentoLicitacao"),
    ("superfatur", "fr:Superfaturamento"),
    ("sobreprec", "fr:Superfaturamento"),
    ("sobre preco", "fr:Superfaturamento"),
    ("conluio", "fr:CartelConluio"),
    ("cartel", "fr:CartelConluio"),
    ("lavagem", "fr:LavagemDinheiro"),
    ("caixa 2", "fr:OutroTipo"),
    ("falsidade ideologica", "fr:FalsidadeIdeologica"),
    ("falso", "fr:DocumentoFalso"),
    ("falsific", "fr:DocumentoFalso"),
    ("documento", "fr:DocumentoFalso"),
    ("peculato", "fr:Peculato"),
    ("desvio", "fr:DesvioRecursosPublicos"),
    ("improbidade", "fr:DesvioRecursosPublicos"),
    ("propina", "fr:Corrupcao"),
    ("corrup", "fr:Corrupcao"),
    ("corrupcao", "fr:Corrupcao"),
    ("corruc", "fr:Corrupcao"),
    ("concuss", "fr:OutroTipo"),
    ("contratual", "fr:FraudeContratual"),
    ("licitac", "fr:FraudeLicitacao"),
    ("licitator", "fr:FraudeLicitacao"),
    ("fraude a licitacao", "fr:FraudeLicitacao"),
    ("competitivo", "fr:FraudeLicitacao"),
    ("fraude contratual", "fr:FraudeContratual"),
    ("banc", "fr:FraudeBancaria"),
    ("fraude", "fr:FraudeLicitacao"),  # leitura mais provável neste corpus
]
FRAUDE_OUTRO = "fr:OutroTipo"


def map_tipo_fraude(label: str):
    """(tipo_fraude, confianca) — confianca 'heuristica' ou 'fallback'."""
    s = norm_up(label).lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    for needle, tipo in FRAUDE_RULES:
        if needle in s:
            return tipo, "heuristica"
    return FRAUDE_OUTRO, "fallback"


# ---------------------------------------------------------------------------
# Construção do grafo por documento
# ---------------------------------------------------------------------------

DOC_ENTITY_CLASSES = {"Pessoa", "Empresa", "Municipio", "Fraude", "OrgaoPublico"}

def nd_id(doc_id, kind, i):
    return f"n:{doc_id}:{kind}:{i}"


def ed_id(doc_id, i):
    return f"e:{doc_id}:{i}"


def build_doc_graph(doc: dict):
    """Retorna (doc_grafo, problemas) — nunca inventa dados; o que for
    incompleto é reportado."""
    problems = []
    doc_id = doc["id"]
    nodes, edges = [], []
    url = doc.get("url") or ""
    noticia_iri = f"ex:Noticia_{doc_hash(url)}"
    titulo = doc.get("title") or ""
    noticia = {
        "id": nd_id(doc_id, "noticia", 0),
        "iri": noticia_iri,
        "type": "fr:Noticia",
        "label": titulo,
        "mencaoOriginal": titulo,
        "nomeNormalizado": norm_up(titulo)[:120],
        "temURL": url,
        "temTitulo": titulo,
        "temDataPublicacao": (doc.get("date") or "")[:10],
        "origin": "llm",
    }
    nodes.append(noticia)

    # --- listas planas → nós ---
    pessoas = doc.get("pessoas") or []
    cargos = doc.get("cargo") or []
    empresas = doc.get("empresas") or []
    municipios = doc.get("municipios") or []
    fraudes = doc.get("fraudes") or []

    pessoa_idx_to_node = {}
    for i, p in enumerate(pessoas):
        p_str = str(p).strip()
        if not p_str:
            if i < len(cargos) and str(cargos[i] or "").strip():
                problems.append(f"pessoa vazia no índice {i} com cargo '{cargos[i]}' — cargo migra sem dono")
            continue
        nn = norm_up(p_str)
        node = {
            "id": nd_id(doc_id, "pessoa", i),
            "iri": iri("Pessoa", nn),
            "type": "fr:Pessoa",
            "label": p_str,
            "mencaoOriginal": p_str,
            "nomeNormalizado": nn,
            "statusPessoa": "fr:StatusNaoInformado",
            "index": i,
            "origin": "llm",
        }
        nodes.append(node)
        pessoa_idx_to_node[i] = node

    empresa_norm_to_node = {}
    for i, e in enumerate(empresas):
        e_str = str(e).strip()
        if not e_str:
            continue
        nn = norm_up(e_str)
        if nn in empresa_norm_to_node:
            continue
        node = {
            "id": nd_id(doc_id, "empresa", i),
            "iri": iri("Empresa", nn),
            "type": "fr:Empresa",
            "label": e_str,
            "mencaoOriginal": e_str,
            "nomeNormalizado": nn,
            "index": i,
            "origin": "llm",
        }
        empresa_norm_to_node.setdefault(nn, node)
        nodes.append(node)

    for i, m in enumerate(municipios):
        m_str = str(m).strip()
        if not m_str:
            continue
        nn = norm_up(m_str)
        node = {
            "id": nd_id(doc_id, "municipio", i),
            "iri": iri("Municipio", nn),
            "type": "fr:Municipio",
            "label": m_str,
            "mencaoOriginal": m_str,
            "nomeNormalizado": nn,
            "index": i,
            "origin": "llm",
        }
        nodes.append(node)

    tipo_fraude_log = []
    for i, f in enumerate(fraudes):
        f_str = str(f).strip()
        if not f_str:
            continue
        nn = norm_up(f_str)
        tipo, conf = map_tipo_fraude(f_str)
        tipo_fraude_log.append({"doc": doc_id, "label": f_str, "tipoFraude": tipo, "confianca": conf})
        node = {
            "id": nd_id(doc_id, "fraude", i),
            "iri": iri("Fraude", nn) + f"_{doc_id}_{i}",
            "type": "fr:Fraude",
            "label": f_str,
            "mencaoOriginal": f_str,
            "nomeNormalizado": nn,
            "tipoFraude": tipo,
            "origemFraude": conf,
            "index": i,
            "origin": "llm",
        }
        nodes.append(node)

    # --- cargos → Role + aresta atuouComo (alinhamento posicional) ---
    for i, c in enumerate(cargos):
        c_str = str(c).strip()
        if not c_str:
            continue
        nn = norm_up(c_str)
        role = {
            "id": nd_id(doc_id, "role", i),
            "iri": f"ex:Role_{doc_id}_{i}",
            "type": "fr:Role",
            "label": c_str,
            "mencaoOriginal": c_str,
            "nomeNormalizado": nn,
            "cargo": c_str,
            "index": i,
            "origin": "llm",
        }
        nodes.append(role)
        dono = pessoa_idx_to_node.get(i)
        if dono is not None:
            nodes[-1]["iri"] = f"ex:Role_{doc_id}_{i}"
            edges.append({
                "id": ed_id(doc_id, len(edges)),
                "s": dono["id"], "p": "fr:atuouComo", "o": role["id"],
                "origin": "llm", "cargoIndex": i,
            })

    # --- aresta Noticia → menciona cada entidade ---
    for node in list(nodes):
        if node["type"] in ("fr:Pessoa", "fr:Empresa", "fr:Municipio", "fr:Fraude", "fr:OrgaoPublico", "fr:Licitacao"):
            edges.append({
                "id": ed_id(doc_id, len(edges)),
                "s": noticia["id"], "p": "fr:menciona", "o": node["id"],
                "origin": "llm", "auto": True,
            })
    # --- Noticia → relataFraude ---
    for node in list(nodes):
        if node["type"] == "fr:Fraude":
            edges.append({
                "id": ed_id(doc_id, len(edges)),
                "s": noticia["id"], "p": "fr:relataFraude", "o": node["id"],
                "origin": "llm", "auto": True,
            })

    grafo_doc = {
        "id": doc_id,
        "titulo": titulo,
        "url": url,
        "text": doc.get("text", ""),
        "date": doc.get("date", ""),
        "nodes": nodes,
        "edges": edges,
    }
    return grafo_doc, problems, tipo_fraude_log


# ---------------------------------------------------------------------------
# Migração de anotações
# ---------------------------------------------------------------------------

def migrate_anot_doc(doc_id: str, anot_doc: dict, grafo_doc: dict, report: dict):
    """Retorna o doc em anotacoes_kg (não muta grafo_doc)."""
    nodes = grafo_doc["nodes"]
    by_id = {n["id"]: n for n in nodes}
    fn_nodes, fn_edges = [], []

    def map_verdicts(attr_source, kind):
        out = {}
        for k, v in (attr_source or {}).items():
            try:
                i = int(k)
            except (TypeError, ValueError):
                report["chaves_nao_numericas"].append({"doc": doc_id, "attr": kind, "chave": k, "valor": v})
                continue
            nid = nd_id(doc_id, kind, i)
            if nid in by_id:
                out[nid] = v
            else:
                report["veredictos_descartados"].append({"doc": doc_id, "attr": kind, "index": i, "verdict": v})
        return out

    verdicts = anot_doc.get("verdicts") or {}
    verdicts_nodes = {}
    verdicts_nodes.update(map_verdicts(verdicts.get("pessoas"), "pessoa"))
    verdicts_nodes.update(map_verdicts(verdicts.get("empresas"), "empresa"))
    verdicts_nodes.update(map_verdicts(verdicts.get("municipios"), "municipio"))
    verdicts_nodes.update(map_verdicts(verdicts.get("fraudes"), "fraude"))
    verdicts_nodes.update(map_verdicts(verdicts.get("cargo"), "role"))

    added = anot_doc.get("added") or {}
    fn_seq = 0

    def add_fn_node(kind, label, slot=None):
        nonlocal fn_seq
        nn = norm_up(label)
        seq = fn_seq
        fn_seq += 1
        node = {
            "id": f"fn:{doc_id}:{kind}:{seq}",
            "iri": f"ex:{kind.capitalize()}_FN_{doc_id}_{seq}",
            "type": {"pessoa": "fr:Pessoa", "empresa": "fr:Empresa", "municipio": "fr:Municipio",
                     "fraude": "fr:Fraude", "role": "fr:Role"}[kind],
            "label": str(label).strip(),
            "mencaoOriginal": str(label).strip(),
            "nomeNormalizado": nn,
            "origin": "fn",
            **({"cargo": str(label).strip()} if kind == "role" else {}),
            **({"tipoFraude": map_tipo_fraude(label)[0]} if kind == "fraude" else {}),
        }
        fn_nodes.append(node)
        edges = []
        if kind in ("pessoa", "empresa", "municipio", "fraude"):
            edges.append({"id": f"fn:{doc_id}:e:{seq}", "s": nd_id(doc_id, "noticia", 0),
                          "p": "fr:menciona" if kind != "fraude" else "fr:relataFraude",
                          "o": node["id"], "origin": "fn", "auto": True})
        fn_edges.extend(edges)
        return node

    pessoa_fn = [add_fn_node("pessoa", p) for p in (added.get("pessoas") or []) if str(p).strip()]
    for e in (added.get("empresas") or []):
        if str(e).strip():
            add_fn_node("empresa", e)
    for m in (added.get("municipios") or []):
        if str(m).strip():
            add_fn_node("municipio", m)
    for f in (added.get("fraudes") or []):
        if str(f).strip():
            add_fn_node("fraude", f)

    cargo_slots = anot_doc.get("cargo_slots") or {}
    for k, c in enumerate(added.get("cargo") or []):
        c_str = str(c).strip()
        if not c_str:
            continue
        dono_idx = cargo_slots.get(str(k))
        role_fn = add_fn_node("role", c_str)
        dono_node = None
        if dono_idx is not None:
            dono_node = by_id.get(nd_id(doc_id, "pessoa", int(dono_idx)))
        if dono_node is not None:
            fn_edges.append({"id": f"fn:{doc_id}:e:atuou:{k}", "s": dono_node["id"],
                             "p": "fr:atuouComo", "o": role_fn["id"], "origin": "fn"})
        else:
            report["roles_fn_sem_dono"].append({"doc": doc_id, "added_cargo_index": k, "cargo": c_str,
                                                "slot": dono_idx})

    return {
        "verdicts_nodes": verdicts_nodes,
        "verdicts_edges": {},   # nenhum veredicto migra direto para arestas
        "added_nodes": fn_nodes,
        "added_edges": fn_edges,
        "note": anot_doc.get("note", ""),
        "done": bool(anot_doc.get("done")),
        "meta": {"cargo_slots": cargo_slots},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--so-checar", action="store_true", help="não grava arquivos")
    ap.add_argument("--force", action="store_true", help="sobrescreve anotacoes_kg.json existente")
    args = ap.parse_args()

    md5_antes = hashlib.md5(ANOT_JSON.read_bytes()).hexdigest()

    docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
    anot = json.loads(ANOT_JSON.read_text(encoding="utf-8")) if ANOT_JSON.exists() else {"docs": {}, "atributos": {}}
    anot_docs = anot.get("docs") or {}

    report = {
        "gerado_em": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "docs_total": len(docs),
        "docs_com_anotacao": len(anot_docs),
        "problemas": [],
        "veredictos_descartados": [],
        "chaves_nao_numericas": [],
        "roles_fn_sem_dono": [],
        "tipo_fraude": [],
        "docs_anotados_sem_base": [d for d in anot_docs if d not in {str(x["id"]) for x in docs}],
        "docs_base_sem_anotacao": [x["id"] for x in docs if str(x["id"]) not in anot_docs],
        "stats": {"nodes": 0, "edges": 0, "veredictos_migrados": 0, "fn_nodes": 0, "fn_edges": 0},
    }

    grafo = {"meta": {"source": "base_processada.json", "ontology": "ontologia/fr_unificada.ttl",
                       "schema_version": SCHEMA_VERSION}, "docs": {}}
    for doc in docs:
        grafo_doc, problems, tf_log = build_doc_graph(doc)
        report["problemas"].extend(problems)
        report["tipo_fraude"].extend(tf_log)
        report["stats"]["nodes"] += len(grafo_doc["nodes"])
        report["stats"]["edges"] += len(grafo_doc["edges"])
        grafo["docs"][str(doc["id"])] = grafo_doc

    anot_kg = {"meta": {"source": "anotacoes.json (migração)",
                         "schema_version": SCHEMA_VERSION,
                         "anotacoes_json_md5_antes": md5_antes}, "docs": {}}
    for doc_id, anot_doc in anot_docs.items():
        grafo_doc = grafo["docs"].get(str(doc_id))
        if grafo_doc is None:
            report["docs_anotados_sem_base"].append(doc_id)
            continue
        kg = migrate_anot_doc(str(doc_id), anot_doc, grafo_doc, report)
        report["stats"]["veredictos_migrados"] += len(kg["verdicts_nodes"])
        report["stats"]["fn_nodes"] += len(kg["added_nodes"])
        report["stats"]["fn_edges"] += len(kg["added_edges"])
        anot_kg["docs"][str(doc_id)] = kg

    md5_depois = hashlib.md5(ANOT_JSON.read_bytes()).hexdigest()
    report["anotacoes_json_intacto"] = md5_antes == md5_depois

    if not args.so_checar:
        GRAFO_BASE.write_text(json.dumps(grafo, ensure_ascii=False, indent=1), encoding="utf-8")
        if ANOT_KG.exists() and not args.force:
            raise SystemExit(f"{ANOT_KG} já existe — use --force para sobrescrever (trabalho humano!)")
        ANOT_KG.write_text(json.dumps(anot_kg, ensure_ascii=False, indent=1), encoding="utf-8")
        RELATORIO.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report["stats"], ensure_ascii=False, indent=1))
    print(f"problemas: {len(report['problemas'])} | veredictos descartados: {len(report['veredictos_descartados'])} | "
          f"roles FN sem dono: {len(report['roles_fn_sem_dono'])} | "
          f"tipo_fraude fallback: {sum(1 for t in report['tipo_fraude'] if t['confianca']=='fallback')}")
    print(f"anotacoes.json intacto: {report['anotacoes_json_intacto']}")
    if args.so_checar:
        print("(dry-run — nada gravado)")


if __name__ == "__main__":
    main()
