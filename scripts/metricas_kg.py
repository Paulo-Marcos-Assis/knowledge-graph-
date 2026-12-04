#!/usr/bin/env python3
"""Métricas do grafo KG (TP/FP/FN/P/R/F1) por classe de nó e tipo de aresta.

Espelha validacao/metricas.py, mas opera sobre grafo_base.json (gerado do
cargas flat) + anotacoes_kg.json (veredictos humanos no grafo).

Só docs com done=True entram na conta. Regras:
  - elemento base (origin=llm) com veredicto "correct"   → TP
  - elemento base (origin=llm) com veredicto "incorrect" → FP
  - elemento adicionado pelo validador (origin=fn)       → FN
  - arestas auto (menção estrutural Noticia→entidade)    → NÃO entram na métrica
  - elementos sem veredicto                              → ignorados
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
try:
    import excluidos
    EXCLUDE_URLS = excluidos.excluded_urls()
except Exception:
    EXCLUDE_URLS = set()
try:
    import chaves_estaveis
except Exception:
    chaves_estaveis = None
GRAFO_BASE_JSON = BASE / "grafo_base.json"
ANOT_KG_JSON = BASE / "anotacoes_kg.json"

NODE_BUCKETS = ["fr:Pessoa", "fr:Empresa", "fr:OrgaoPublico", "fr:Municipio", "fr:Localidade",
                "fr:Licitacao", "fr:Fraude", "fr:Role"]
EDGE_BUCKETS = ["fr:atuouComo", "fr:envolvePessoa", "fr:envolveEmpresa", "fr:envolveOrgao",
                "fr:ocorreEm", "fr:tipoFraude", "fr:menciona", "fr:relataFraude",
                "fr:relacionadaCom", "fr:socioDe", "fr:realizadaPor", "fr:possuiModalidade"]
LABEL = {
    "fr:Pessoa": "Pessoa", "fr:Empresa": "Empresa", "fr:OrgaoPublico": "Órgão Público",
    "fr:Municipio": "Município", "fr:Localidade": "Localidade", "fr:Licitacao": "Licitação",
    "fr:Fraude": "Fraude", "fr:Role": "Role (Cargo)",
    "fr:atuouComo": "atuouComo", "fr:envolvePessoa": "envolvePessoa",
    "fr:envolveEmpresa": "envolveEmpresa", "fr:envolveOrgao": "envolveOrgao",
    "fr:ocorreEm": "ocorreEm", "fr:tipoFraude": "tipoFraude", "fr:menciona": "menciona",
    "fr:relataFraude": "relataFraude", "fr:relacionadaCom": "relacionadaCom",
    "fr:socioDe": "socioDe", "fr:realizadaPor": "realizadaPor", "fr:possuiModalidade": "possuiModalidade",
}


def _prf(tp, fp, fn):
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    jac = tp / (tp + fp + fn) if (tp + fp + fn) else 0.0
    return p, r, f, jac


def buckets():
    return {b: {"tp": 0, "fp": 0, "fn": 0, "_items_fp": [], "_items_fn": []}
            for b in NODE_BUCKETS + EDGE_BUCKETS}


def load(base_path=None, anot_path=None):
    bp = Path(base_path) if base_path else GRAFO_BASE_JSON
    ap = Path(anot_path) if anot_path else ANOT_KG_JSON
    if not bp.exists():
        sys.exit(f"{bp.name} não existe")
    base = json.loads(bp.read_text(encoding="utf-8"))
    if ap.exists():
        anot = json.loads(ap.read_text(encoding="utf-8"))
    else:
        anot = {"docs": {}}
    return base, anot.get("docs", {})


def compute_metrics(somente_concluidos: bool = True, base_path=None, anot_path=None):
    base, kg_docs = load(base_path=base_path, anot_path=anot_path)

    por = buckets()
    docs_avaliados = 0
    pendentes_total = 0
    excluidos_skipped = 0

    for doc_id, doc in base["docs"].items():
        if (doc.get("url") or "") in EXCLUDE_URLS:
            excluidos_skipped += 1
            continue
        a = kg_docs.get(str(doc_id)) or {}
        if somente_concluidos and not a.get("done"):
            continue
        if chaves_estaveis is not None:
            a = chaves_estaveis.resolve_anot(a, doc)
        docs_avaliados += 1
        vn = a.get("verdicts_nodes") or {}
        ve = a.get("verdicts_edges") or {}

        fn_node_ids, fn_edge_ids = set(), set()
        for n in a.get("added_nodes") or []:
            if isinstance(n, dict) and n.get("id"):
                fn_node_ids.add(n["id"])
                por[n.get("type", "fr:Fraude")]["fn"] += 1
        for e in a.get("added_edges") or []:
            if isinstance(e, dict) and e.get("id"):
                fn_edge_ids.add(e["id"])
                por[e.get("p", "fr:menciona")]["fn"] += 1

        for n in doc["nodes"]:
            if n.get("type") not in por:
                continue
            v = vn.get(n["id"])
            if v == "correct":
                por[n["type"]]["tp"] += 1
            elif v == "incorrect":
                por[n["type"]]["fp"] += 1
                por[n["type"]]["_items_fp"].append(n.get("label", n["id"]))
            else:
                pendentes_total += 1
        for e in doc["edges"]:
            if e.get("auto"):  # menções estruturais não contam
                continue
            if e.get("p") not in por:
                continue
            v = ve.get(e["id"])
            if v == "correct":
                por[e["p"]]["tp"] += 1
            elif v == "incorrect":
                por[e["p"]]["fp"] += 1
                por[e["p"]]["_items_fp"].append(e["p"])
            else:
                pendentes_total += 1

    por_out = {}
    for b in NODE_BUCKETS + EDGE_BUCKETS:
        s = por[b]
        p, r, f, jac = _prf(s["tp"], s["fp"], s["fn"])
        por_out[b] = {
            "label": LABEL.get(b, b),
            "kind": "aresta" if b in EDGE_BUCKETS else "nó",
            "tp": s["tp"], "fp": s["fp"], "fn": s["fn"],
            "precisao": p, "recall": r, "f1": f,
            "fp_items": s["_items_fp"][:200],
            "fn_items": s["_items_fn"][:200],
        }

    P = [por_out[b]["precisao"] for b in EDGE_BUCKETS + NODE_BUCKETS]
    R = [por_out[b]["recall"] for b in EDGE_BUCKETS + NODE_BUCKETS]
    F = [por_out[b]["f1"] for b in EDGE_BUCKETS + NODE_BUCKETS]
    TP = sum(por[b]["tp"] for b in NODE_BUCKETS + EDGE_BUCKETS)
    FP = sum(por[b]["fp"] for b in NODE_BUCKETS + EDGE_BUCKETS)
    FN = sum(por[b]["fn"] for b in NODE_BUCKETS + EDGE_BUCKETS)
    p, r, f, jac = _prf(TP, FP, FN)

    return {
        "docs_avaliados": docs_avaliados,
        "docs_totais": len(base["docs"]),
        "docs_excluidos": excluidos_skipped,
        "pendentes_itens": pendentes_total,
        "por_elemento": por_out,
        "micro": {"tp": TP, "fp": FP, "fn": FN, "precisao": p, "recall": r, "f1": f},
        "macro": {"precisao": sum(P) / len(P), "recall": sum(R) / len(R), "f1": sum(F) / len(F)},
    }


def _fmt(m):
    print(f"Docs avaliados: {m['docs_avaliados']}/{m['docs_totais']} (excluídos do escopo: {m.get('docs_excluidos', 0)}; pendentes: {m['pendentes_itens']})")
    print(f"{'Elemento':18s} {'tp':>3} {'fp':>3} {'fn':>3}  {'P':>5} {'R':>5} {'F1':>5}")
    for b, a in m["por_elemento"].items():
        print(f"{a['label']:18s} {a['tp']:3d} {a['fp']:3d} {a['fn']:3d}  "
              f"{a['precisao']:.3f} {a['recall']:.3f} {a['f1']:.3f}")
    mic = m["micro"]
    print(f"MICRO              P={mic['precisao']:.3f} R={mic['recall']:.3f} F1={mic['f1']:.3f}")
    print(f"MACRO              F1={m['macro']['f1']:.3f}")


if __name__ == "__main__":
    _fmt(compute_metrics(somente_concluidos=False) if "--todos" in sys.argv else compute_metrics())
