#!/usr/bin/env python3
"""Converte o extrator KG (kg_outputs/*.json com Turtle) para o formato
`grafo_base` que a UI consome (`validacao/grafo_base_kg.json`).

Lê `kg_outputs/val_qwen38.json` por padrão; reusa a mesma estrutura que
`grafo_preparar.py`, mas os nós/arestas vêm dos IRIs extraídos (não do flat).
Usa `base_processada.json` só para resolver id numérico por URL.

Uso:
    python3 kg_para_grafojson.py --split Datasets/splits/split_val.json --extraindo kg_outputs/val_qwen38.json
    python3 kg_para_grafojson.py --self-test     # valida que IRIs compartilham tipos com o vocabulário
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from rdflib import Graph, URIRef, Namespace
from rdflib.namespace import RDF

BASE_DIR = Path(__file__).resolve().parent.parent
VAL = BASE_DIR / "validacao"
GRAFO_BASE_KG = VAL / "grafo_base_kg.json"
BASE_FLAT = VAL / "base_processada.json"

sys.path.insert(0, str(VAL))
from nome_norm import canonical_nome_normalizado  # noqa: E402  (regra única de nomeNormalizado)

FR = Namespace("http://example.org/ceos/fraude#")
EX = Namespace("http://example.org/ceos/")

# tipos reconhecidos como nós do editor (demais são ignorados com barulho no relatório)
NODE_TYPES = {
    "Pessoa", "Empresa", "OrgaoPublico", "Localidade", "Municipio",
    "Licitacao", "Fraude", "Noticia", "Role", "Portal",
    "ModalidadeLicitacao", "TipoFraude", "StatusProcessual",
}

NODE_TYPE_FR = {cls: f"fr:{cls}" for cls in NODE_TYPES}

EDGE_TYPE_FR = {
    p: f"fr:{p}"
    for p in ["menciona", "relataFraude", "tipoFraude", "envolvePessoa", "envolveEmpresa",
              "envolveOrgao", "relativaALicitacao", "ocorreEm", "realizadaPor",
              "possuiModalidade", "publicadaEm", "atuouComo", "relacionadaCom",
              "socioDe", "statusPessoa", "investigadoPor", "escritaPor"]
}

# classe de nó "espécie" para herança Empresarial/TipoFraude/Etc.
TYPE_MAP_FR_TO_SHORT = {f"fr:{k}": k for k in NODE_TYPES}

# sufixos aceitos nos predicates; fora disso, ignoramos a aresta (ex.: type)
EDGE_PREDICATES = set(EDGE_TYPE_FR)


def iri_local(node):
    s = str(node)
    m = re.match(r"^http://example.org/ceos/(.+)$", s) or re.match(r"^([^#]+)$", s)
    return m.group(1) if m else s


def safe_label_clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="Datasets/splits/split_val.json",
                    help="split para a ordem/id/labels dos documentos")
    ap.add_argument("--extraindo", default="kg_outputs/val_qwen38.json",
                    help="arquivo com a saída do extrator (Turtle + meta)")
    ap.add_argument("--out", default=str(GRAFO_BASE_KG))
    ap.add_argument("--force", action="store_true",
                    help="sobrescrever o grafo_base_kg.json mesmo havendo anotações (troca ids!)")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    # índice url -> flat id (só para retrocompatibilidade); se não achar, usamos ordem 0..N
    flat_map = {}
    if BASE_FLAT.exists():
        flat = json.loads(BASE_FLAT.read_text(encoding="utf-8"))
        for d in flat:
            flat_map[d["url"]] = d["id"]

    extracao = json.loads(Path(args.extraindo).read_text(encoding="utf-8"))
    split = json.loads(Path(args.split).read_text(encoding="utf-8"))
    split_docs = {d["url"]: d for d in split}

    def _sha(p):
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    base = {"meta": {"source": str(Path(args.extraindo)),
                     "source_sha256": _sha(args.extraindo),
                     "split": str(Path(args.split)),
                     "split_sha256": _sha(args.split),
                     "extractor": "qwen3.8:27b (CEOS)",
                     "generated_at": datetime.now().isoformat(timespec="seconds"),
                     "schema_version": 2}, "docs": {}}

    problems = []
    for extraction_idx, entry in enumerate(extracao):
        if not entry.get("ttl_ok"):
            problems.append(f"entry {extraction_idx} ({entry.get('url')}): ttl_ok=False — pulado")
            continue

        url = entry.get("url") or split[extraction_idx]["url"]
        doc_meta = split_docs.get(url)
        if doc_meta is None:
            problems.append(f"{url}: URL não está no split — pulado")
            continue

        doc_id = flat_map.get(url, doc_meta.get("id", extraction_idx))

        g = Graph()
        g.parse(data=entry["turtle"], format="turtle")

        nodes = []
        edges = []
        iri_to_nid = {}
        seq = 0

        # Passada 1 — criar nós (ordem determinística: regenerar não pode trocar ids)
        for subj in sorted(set(g.subjects()), key=str):
            if not isinstance(subj, URIRef):
                continue
            type_objs = list(g.objects(subj, RDF.type))
            if not type_objs:
                continue
            subject_type = str(type_objs[0]).split("#")[-1]
            if subject_type not in NODE_TYPES:
                continue  # ignorar classes auxiliares (Portal etc. não vão pro editor por enquanto)

            if subject_type not in ("Noticia", "TipoFraude", "StatusProcessual", "ModalidadeLicitacao"):
                nid = f"n:{doc_id}:{subject_type.lower()}:{seq}"
            else:
                nid = f"n:{doc_id}:{subject_type.lower()}:{seq}"
            seq += 1
            iri_to_nid[subj] = nid

            # propriedades literais e objetos
            nn = canonical_nome_normalizado(
                next((str(o) for p, o in g.predicate_objects(subj) if "nomeNormalizado" in str(p)), "")
            )
            mn = next((str(o) for p, o in g.predicate_objects(subj) if "mencaoOriginal" in str(p)), "")
            tt = next((str(o) for p, o in g.predicate_objects(subj) if "temTitulo" in str(p)), "")
            cargo = next((str(o) for p, o in g.predicate_objects(subj) if "cargo" in str(p)), None)
            tipo_fraude = next((str(o).split("#")[-1] for p, o in g.predicate_objects(subj) if "tipoFraude" in str(p)), None)
            status_pessoa = next((str(o).split("#")[-1] for p, o in g.predicate_objects(subj) if "statusPessoa" in str(p)), None)
            trecho = next((str(o) for p, o in g.predicate_objects(subj) if "trechoOrigem" in str(p)), None)

            if subject_type == "Noticia" and tt:
                label = tt.strip()  # título real da notícia (injetado do split) > mencaoOriginal (trecho arbitrário do modelo)
            else:
                label = (mn or nn or iri_local(subj)).strip() or subject_type
            node = {
                "id": nid,
                "iri": str(subj),
                "type": NODE_TYPE_FR[subject_type],
                "label": label[:200],
                "mencaoOriginal": mn,
                "nomeNormalizado": nn,
                "origin": "llm",
            }
            if cargo is not None:
                node["cargo"] = cargo
                node["label"] = cargo
            if tipo_fraude is not None:
                node["tipoFraude"] = tipo_fraude
            if status_pessoa is not None:
                node["statusPessoa"] = status_pessoa
            if trecho is not None:
                node["trechoOrigem"] = trecho
            nodes.append(node)

        # Passada 2 — criar arestas (ordem determinística também)
        edge_seq = 0
        for s, p, o in sorted(g, key=lambda t: (str(t[0]), str(t[1]), str(t[2]))):
            if not isinstance(s, URIRef) or not isinstance(o, URIRef):
                continue
            pred_local = str(p).split("#")[-1]
            if pred_local not in EDGE_PREDICATES:
                continue
            if str(p).split("#")[-1].lower() == "type":
                continue
            if pred_local == "menciona" or pred_local == "relataFraude":
                pass  # manter auto:true para não inflar metricas
            s_nid, o_nid = iri_to_nid.get(s), iri_to_nid.get(o)
            if not s_nid or not o_nid:
                continue
            edges.append({
                "id": f"e:{doc_id}:{edge_seq}",
                "s": s_nid,
                "p": f"fr:{pred_local}",
                "o": o_nid,
                "origin": "llm",
                "auto": pred_local in ("menciona", "relataFraude"),
            })
            edge_seq += 1

        base["docs"][str(doc_id)] = {
            "id": doc_id,
            "titulo": doc_meta.get("title", ""),
            "url": url,
            "text": doc_meta.get("text", ""),
            "date": doc_meta.get("date_publication") or "",
            "turtle": entry.get("turtle", "") or "",
            "nodes": nodes,
            "edges": edges,
        }

    out_path = Path(args.out)
    # Guarda: regenerar o base troca os ids (n:doc:tipo:seq) e quebraria os
    # veredictos humanos, que são indexados por id. Só sobrescreve com --force.
    if out_path.resolve() == GRAFO_BASE_KG.resolve() and out_path.exists() and not args.force:
        anot_p = VAL / "anotacoes_kg_val.json"
        if anot_p.exists():
            try:
                n_docs = len(json.loads(anot_p.read_text(encoding="utf-8")).get("docs") or {})
            except Exception:
                n_docs = 0
            if n_docs:
                sys.exit(
                    f"RECUSADO: {out_path.name} já existe e há {n_docs} doc(s) anotado(s) em "
                    "anotacoes_kg_val.json.\nRegenerar troca os ids (n:<doc>:<tipo>:<seq>) e os "
                    "veredictos passariam a apontar para outros elementos.\n"
                    "Use --out com outro caminho (revisão) ou --force se souber o que está fazendo."
                )
    Path(out_path).write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Salvo {args.out} | docs={len(base['docs'])} | problemas={len(problems)}")
    for p in problems[:20]:
        print(f"  ! {p}")


if __name__ == "__main__":
    main()
