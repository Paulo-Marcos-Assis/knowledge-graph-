#!/usr/bin/env python3
"""Exporta o grafo validado (grafo_base.json + anotacoes_kg.json + overrides)
para Turtle e valida com SHACL contra ontologia/shapes.ttl.

Uso:
    python3 scripts/grafo_export_turtle.py                # só docs com done=true
    python3 scripts/grafo_export_turtle.py --todos        # todos os docs
    python3 scripts/grafo_export_turtle.py --out validacao/grafo_export.ttl

Não altera nenhum arquivo de entrada. Saída: .ttl + relatório JSON no stdout.
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
try:
    sys.path.insert(0, str(BASE_DIR / "validacao"))
    import chaves_estaveis
except Exception:
    chaves_estaveis = None
GRAFO_BASE = BASE_DIR / "validacao" / "grafo_base.json"
ANOT_KG = BASE_DIR / "validacao" / "anotacoes_kg.json"
SHAPES = BASE_DIR / "ontologia" / "shapes.ttl"
OUT_DEFAULT = BASE_DIR / "validacao" / "grafo_export.ttl"
ONTOLOGIA = BASE_DIR / "ontologia" / "fr_unificada.ttl"

PREFIXES = """@prefix fr: <http://example.org/ceos/fraude#> .
@prefix ex: <http://example.org/ceos/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
"""


def load(base_path=None, anot_path=None):
    bp = Path(base_path) if base_path else GRAFO_BASE
    ap = Path(anot_path) if anot_path else ANOT_KG
    base = json.loads(bp.read_text(encoding="utf-8")) if bp.exists() else None
    if base is None:
        sys.exit(f"{bp.name} não existe")
    if ap.exists():
        kg = json.loads(ap.read_text(encoding="utf-8"))
    else:
        kg = {"docs": {}}
    return base, kg.get("docs", {})


def esc_lit(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def is_iso_date(s: str) -> bool:
    s = str(s).strip()
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def fr_term(v: str) -> str:
    """Vocabulário fr: aceita valores já prefixados e valores crus do base."""
    s = str(v).strip()
    return s if s.startswith("fr:") else f"fr:{s}"


def apply_fields(obj: dict, ov: dict | None, fields) -> dict:
    """Aplica campos de override (nó ou aresta) sem alterar o objeto original."""
    out = dict(obj)
    if isinstance(ov, dict):
        for k in fields:
            v = ov.get(k)
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
    return out


def apply_overrides(node: dict, ov: dict | None):
    return apply_fields(
        node, ov,
        ("label", "cargo", "tipoFraude", "statusPessoa", "mencaoOriginal",
         "nomeNormalizado", "trechoOrigem"),
    )


def apply_edge_overrides(edge: dict, ov: dict | None):
    return apply_fields(edge, ov, ("tipoRelacao",))


def keep_approved(item: dict, verdicts: dict, overrides: dict) -> bool:
    """✗ puro não entra no ouro; ✗ com correção entra na versão corrigida."""
    iid = item.get("id")
    return not (verdicts.get(iid) == "incorrect" and not overrides.get(iid))


def iri_ref(iri: str) -> str:
    s = str(iri)
    if s.startswith("http://example.org/ceos/fraude#"):
        return "fr:" + s.split("#", 1)[1]
    if s.startswith("http://example.org/ceos/"):
        return "ex:" + s[len("http://example.org/ceos/"):]
    m = re.match(r"^(fr|ex):([A-Za-z0-9_]+)$", s)
    if not m:
        raise ValueError(f"IRI inesperado: {iri}")
    return f"{m.group(1)}:{m.group(2)}"


def fn_iri(node: dict) -> str:
    """IRI determinístico para nó FN (criado pelo validador) — hash do id."""
    cls = str(node.get("type", "fr:Entidade")).split(":")[-1]
    h = hashlib.md5(str(node.get("id", "")).encode("utf-8")).hexdigest()[:10].upper()
    return f"ex:{cls}_FN_{h}"


def ensure_iri(node: dict) -> dict:
    n = dict(node)
    if not n.get("iri"):
        n["iri"] = fn_iri(n)
    return n


def doc_triples(grafo_doc, anot_slice):
    """Gera linhas Turtle do gold graph: ✓ + FNs + versão corrigida; ✗ puro fora."""
    if chaves_estaveis is not None:
        anot_slice = chaves_estaveis.resolve_anot(anot_slice, grafo_doc)
    ov = anot_slice.get("overrides") or {}
    vn = anot_slice.get("verdicts_nodes") or {}
    ve = anot_slice.get("verdicts_edges") or {}
    lines = []
    base_nodes = [n for n in grafo_doc["nodes"] if keep_approved(n, vn, ov)]
    fn_nodes = [ensure_iri(dict(n)) for n in anot_slice.get("added_nodes", []) if isinstance(n, dict)]
    all_nodes = [apply_overrides(n, ov.get(n["id"])) for n in base_nodes] + fn_nodes
    kept_ids = {n["id"] for n in all_nodes}

    candidatos = [e for e in grafo_doc["edges"] if keep_approved(e, ve, ov)] + \
                 [dict(e) for e in anot_slice.get("added_edges", []) if isinstance(e, dict)]
    all_edges = [apply_edge_overrides(e, ov.get(e["id"])) for e in candidatos
                 if e.get("s") in kept_ids and e.get("o") in kept_ids]
    id_to_iri = {n["id"]: n["iri"] for n in all_nodes}

    for n in all_nodes:
        iri = iri_ref(n["iri"])
        t = n["type"]
        lines.append(f"{iri} a {t} ;")
        if n.get("mencaoOriginal"):
            lines.append(f"    fr:mencaoOriginal {esc_lit(n['mencaoOriginal'])} ;")
        if n.get("nomeNormalizado"):
            lines.append(f"    fr:nomeNormalizado {esc_lit(n['nomeNormalizado'])} ;")
        if t == "fr:Pessoa" and n.get("statusPessoa"):
            lines.append(f"    fr:statusPessoa {fr_term(n['statusPessoa'])} ;")
        if t == "fr:Role":
            if n.get("cargo"):
                lines.append(f"    fr:cargo {esc_lit(n['cargo'])} ;")
            if n.get("periodoInicio"):
                lines.append(f"    fr:periodoInicio {esc_lit(n['periodoInicio'])}^^xsd:gYear ;")
            if n.get("periodoFim"):
                lines.append(f"    fr:periodoFim {esc_lit(n['periodoFim'])}^^xsd:gYear ;")
        if t == "fr:Fraude":
            if n.get("tipoFraude"):
                lines.append(f"    fr:tipoFraude {fr_term(n['tipoFraude'])} ;")
            if n.get("trechoOrigem"):
                lines.append(f"    fr:trechoOrigem {esc_lit(n['trechoOrigem'])} ;")
        if t == "fr:Noticia":
            if n.get("temURL"):
                lines.append(f"    fr:temURL {esc_lit(n['temURL'])}^^xsd:anyURI ;")
            if n.get("temTitulo"):
                lines.append(f"    fr:temTitulo {esc_lit(n['temTitulo'])} ;")
            if is_iso_date(n.get("temDataPublicacao", "")):
                lines.append(f"    fr:temDataPublicacao \"{n['temDataPublicacao']}\"^^xsd:date ;")
        # fecha o bloco de propriedades (último ; → .)
        if lines[-1].endswith(";"):
            lines[-1] = lines[-1][:-2] + " ."
        lines.append("")

    for e in all_edges:
        s, p, o = e.get("s"), e.get("p"), e.get("o")
        if not (s and p and o):
            continue
        si, oi = id_to_iri.get(s), id_to_iri.get(o)
        if not si or not oi:
            continue
        tipo_rel = e.get("tipoRelacao")
        if p == "fr:relacionadaCom" and tipo_rel:
            lines.append(f"{iri_ref(si)} {p} {iri_ref(oi)} .")
            lines.append(f"{iri_ref(si)} fr:tipoRelacao {esc_lit(tipo_rel)} .")
        else:
            lines.append(f"{iri_ref(si)} {p} {iri_ref(oi)} .")

    return "\n".join(lines)


def generate_export(todos: bool = False, base_path=None, anot_path=None):
    """Constrói o Turtle do grafo (docs done, ou todos) e valida sintaxe.

    Retorna (ttl_text, stats). NÃO escreve em disco.
    """
    base, kg_docs = load(base_path=base_path, anot_path=anot_path)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "validacao"))
        import excluidos
        excluidos_urls = excluidos.excluded_urls()
    except Exception:
        excluidos_urls = set()
    done_ids = {d for d, a in kg_docs.items() if a.get("done")}
    doc_ids = list(base["docs"].keys()) if todos else sorted(done_ids)
    excluidos_pulados = 0
    if excluidos_urls:
        novos_ids = []
        for d in doc_ids:
            u = (base["docs"].get(str(d)) or {}).get("url", "")
            if u in excluidos_urls:
                excluidos_pulados += 1
            else:
                novos_ids.append(d)
        doc_ids = novos_ids

    body = []
    stats = {"docs_exportados": 0, "docs_total": len(doc_ids),
             "triples": 0, "noticias_sem_data_valida": 0, "fn_nodes": 0, "fn_edges": 0,
             "docs_excluidos": excluidos_pulados}
    for doc_id in doc_ids:
        g = base["docs"].get(str(doc_id))
        if not g:
            continue
        slice_ = kg_docs.get(str(doc_id)) or {}
        body.append(doc_triples(g, slice_))
        stats["docs_exportados"] += 1
        stats["fn_nodes"] += len([n for n in slice_.get("added_nodes", []) if isinstance(n, dict)])
        stats["fn_edges"] += len([e for e in slice_.get("added_edges", []) if isinstance(e, dict)])
        if not is_iso_date(g.get("date", "")):
            stats["noticias_sem_data_valida"] += 1

    txt = PREFIXES + "\n" + "\n".join(body) + "\n"
    from rdflib import Graph
    g = Graph()
    g.parse(data=txt, format="turtle")
    stats["triples"] = len(g)
    return txt, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--todos", action="store_true", help="exportar todos os docs (não só done)")
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    ap.add_argument("--shacl", action="store_true", help="rodar pyshacl (pode demorar)")
    ap.add_argument("--base", default=None, help="grafo_base JSON (default: validacao/grafo_base.json)")
    ap.add_argument("--anot", default=None, help="anotacoes JSON (default: validacao/anotacoes_kg.json)")
    args = ap.parse_args()

    txt, stats = generate_export(todos=args.todos, base_path=args.base, anot_path=args.anot)
    Path(args.out).write_text(txt, encoding="utf-8")
    stats["arquivo"] = str(args.out)

    if args.shacl:
        import pyshacl
        conforms, results_graph, results_text = pyshacl.validate(
            txt, shacl_graph=str(SHAPES), ont_graph=str(ONTOLOGIA), inference="rdfs",
            data_graph_format="turtle", shacl_graph_format="turtle", ont_graph_format="turtle",
            meta_shacl=False, advanced=True,
        )
        stats["shacl_conforms"] = bool(conforms)
        stats["shacl_report"] = results_text if not conforms else "CONFORMS: True (0 violations)"

    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
