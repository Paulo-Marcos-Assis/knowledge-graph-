#!/usr/bin/env python3
"""Remapeia anotações em grafo (por ID posicional) para os IDs atuais do base.

Problema: os IDs `n:<doc>:<tipo>:<seq>` e `e:<doc>:<seq>` são posicionais.
Regenerar `grafo_base_kg.json` reordena/reusa os IDs, então veredictos,
overrides e FNs passam a apontar para outro elemento (ou somem) sem erro visível.

Solução: reancorar cada anotação na identidade estável:
  - nó    -> IRI (`http://example.org/ceos/...`), com fallback (tipo único no doc)
  - aresta-> tripla (predicado, IRI_sujeito, IRI_objeto)

Uso:
  python3 scripts/remap_anotacoes_kg.py                 # dry-run: relatório, não escreve
  python3 scripts/remap_anotacoes_kg.py --apply         # grava (backup automático)
  python3 scripts/remap_anotacoes_kg.py --apply --out X.json

Regra de segurança:
  - NÃO remapeia por "ID exato" quando o doc foi anotado num base antigo (evita
    atribuir um veredicto a outro elemento).
  - O que não puder ser reancorado com segurança é REMOVIDO do veredicto e listado
    no relatório (volta a ficar pendente na UI); docs afetados têm done=false.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VALID = ROOT / "validacao"
sys.path.insert(0, str(VALID))
try:
    import chaves_estaveis
except Exception:
    chaves_estaveis = None
BASE_CUR = VALID / "grafo_base_kg.json"
ANOT = VALID / "anotacoes_kg_val.json"

# backups conhecidos, do mais recente para o mais antigo
BACKUPS = [
    VALID / "grafo_base_kg.bak-nome-2026-11-24.json",
    VALID / "grafo_base_kg.bak-2026-11-18.json",
]

TYPE_MAP = {
    "noticia": "fr:Noticia",
    "empresa": "fr:Empresa",
    "pessoa": "fr:Pessoa",
    "role": "fr:Role",
    "fraude": "fr:Fraude",
    "municipio": "fr:Municipio",
    "orgaopublico": "fr:OrgaoPublico",
    "localidade": "fr:Localidade",
    "licitacao": "fr:Licitacao",
}


def norm(s):
    if not s:
        return None
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", "_", s).strip("_")


def norm_iri(iri):
    if not iri:
        return None
    return re.sub(r"S(?=_|$)", "", norm(iri.split("/")[-1]))


def triples(doc):
    iri = {n["id"]: n.get("iri") for n in doc.get("nodes", [])}
    return {
        e["id"]: (e["p"], iri.get(e["s"], e["s"]), iri.get(e["o"], e["o"]))
        for e in doc.get("edges", [])
    }


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="grava o resultado (com backup)")
    ap.add_argument("--out", type=Path, help="arquivo de saída (default: o próprio anotacoes_kg_val.json)")
    ap.add_argument("--anot", type=Path, default=ANOT)
    ap.add_argument("--base", type=Path, default=BASE_CUR)
    ap.add_argument("--map", action="append", default=[],
                    help="força a base de um doc: --map 740=bak18")
    args = ap.parse_args()

    forced = {}
    for m in args.map:
        did, _, tag = m.partition("=")
        forced[did.strip()] = tag.strip()

    cur_all = load_json(args.base).get("docs", {})
    anot = load_json(args.anot)
    docs_anot = anot.get("docs", {})

    bases = [("cur", cur_all)]
    for tag, p in (("bak24", VALID / "grafo_base_kg.bak-nome-2026-11-24.json"),
                   ("bak18", VALID / "grafo_base_kg.bak-2026-11-18.json")):
        if p.exists():
            bases.append((tag, load_json(p).get("docs", {})))

    # Base em que cada doc foi anotado (inferida por análise em 2026-11-25).
    # Pode ser sobrescrita: --map 740=bak18 --map 793=bak18
    DEFAULT_BASE = {
        "476": "cur", "703": "cur", "763": "cur",
        "740": "bak18", "793": "bak18",
    }

    report = {"gerado_em": datetime.now().isoformat(timespec="seconds"),
              "docs": {}, "totais": defaultdict(int), "aplicado": False}

    out = json.loads(json.dumps(anot))  # deep copy
    out_docs = out.setdefault("docs", {})

    for did in sorted(docs_anot, key=lambda x: int(x)):
        a = docs_anot[did]
        cur = cur_all.get(did)
        if not cur:
            report["docs"][did] = {"erro": "doc ausente no base atual"}
            continue
        if not (a.get("verdicts_nodes") or a.get("verdicts_edges") or a.get("overrides")):
            continue

        # --- base em que a anotação foi feita (mapa de análise + override) ---
        want = forced.get(did) or DEFAULT_BASE.get(did, "cur")
        allb = dict(bases).get(want)
        best_tag, best_doc = want, (allb.get(did) if allb else None)
        if best_doc is None:
            best_tag, best_doc = "cur", cur

        # --- mapas do base atual ---
        by_iri = {n.get("iri"): n["id"] for n in cur.get("nodes", []) if n.get("iri")}
        by_norm = defaultdict(list)
        by_type = defaultdict(list)
        for n in cur.get("nodes", []):
            by_norm[norm_iri(n.get("iri"))].append(n["id"])
            by_type[n["type"]].append(n["id"])
        nid_cur = {n["id"] for n in cur.get("nodes", [])}

        old_nid = {n["id"]: n for n in best_doc.get("nodes", [])}
        node_map, dropped_n, used = {}, [], set()
        vnodes = a.get("verdicts_nodes", {})

        # Passo 1: IRI (identidade estável)
        for vid, v in vnodes.items():
            old = old_nid.get(vid)
            if old and old.get("iri"):
                iri = old["iri"]
                tgt = by_iri.get(iri)
                if not tgt:
                    c = by_norm.get(norm_iri(iri), [])
                    tgt = c[0] if len(c) == 1 else None
                if tgt and tgt not in used:
                    node_map[vid] = tgt
                    used.add(tgt)

        # Passo 2: ID exato (só quando o doc foi anotado no base atual)
        if best_tag == "cur":
            for vid, v in vnodes.items():
                if vid not in node_map and vid in nid_cur and vid not in used:
                    node_map[vid] = vid
                    used.add(vid)

        # Passo 3: tipo único restante; o resto fica pendente
        for vid, v in vnodes.items():
            if vid in node_map:
                continue
            typ = vid.split(":")[2] if ":" in vid else ""
            t = TYPE_MAP.get(typ, "fr:" + typ.capitalize())
            cand = [x for x in by_type.get(t, []) if x not in used]
            if len(cand) == 1:
                node_map[vid] = cand[0]
                used.add(cand[0])
            else:
                reason = "ambiguo" if by_type.get(t) else "perdido"
                dropped_n.append((vid, v, reason))

        # --- arestas por tripla ---
        ct = triples(cur)
        ctn = {k: (p, norm_iri(s), norm_iri(o)) for k, (p, s, o) in ct.items()}
        et = triples(best_doc)
        e_map, dropped_e, used_e = {}, [], set()
        for eid, v in a.get("verdicts_edges", {}).items():
            t = et.get(eid)
            tgt = None
            if t:
                for k, tri in ct.items():
                    if tri == t:
                        tgt = k
                        break
                if not tgt:
                    tn = (t[0], norm_iri(t[1]), norm_iri(t[2]))
                    for k, tri in ct.items():
                        if (tri[0], norm_iri(tri[1]), norm_iri(tri[2])) == tn:
                            tgt = k
                            break
            if not tgt and best_tag == "cur" and eid in ct:
                tgt = eid
            if tgt and tgt not in used_e:
                e_map[eid] = tgt
                used_e.add(tgt)
            else:
                dropped_e.append((eid, v, "colisao" if tgt else "perdida/ambigua"))

        # --- overrides reancorados ---
        ov_map, dropped_ov = {}, []
        for vid, ov in (a.get("overrides") or {}).items():
            if vid in node_map:
                ov_map[node_map[vid]] = ov
            else:
                dropped_ov.append(vid)

        # --- aplica no output ---
        o = out_docs[did]
        o["verdicts_nodes"] = {node_map[k]: v for k, v in a.get("verdicts_nodes", {}).items() if k in node_map}
        o["verdicts_edges"] = {e_map[k]: v for k, v in a.get("verdicts_edges", {}).items() if k in e_map}
        o["overrides"] = ov_map
        # FNs: mantém; mas valida referências de arestas FN
        fn_ids = {n.get("id") for n in (o.get("added_nodes") or []) if isinstance(n, dict)}
        dangling = []
        for e in o.get("added_edges") or []:
            for side in ("s", "o"):
                ref = e.get(side)
                if ref and ref not in fn_ids and ref not in nid_cur:
                    dangling.append((e.get("id"), side, ref))
        # done: se perdeu veredicto, reabre
        reopened = bool(dropped_n or dropped_e) and bool(a.get("done"))
        if dropped_n or dropped_e:
            o["done"] = False

        # schema v2: além dos ids atuais, grava chaves estáveis (IRI/tripla)
        if chaves_estaveis is not None:
            orf_ant = a.get("orfaos") if isinstance(a.get("orfaos"), dict) else {}
            stab = chaves_estaveis.stabilize_anot(o, cur)
            if orf_ant:
                orf = dict(stab.get("orfaos") or {})
                for sec in ("verdicts_nodes", "verdicts_edges", "overrides"):
                    merged = dict(orf_ant.get(sec) or {})
                    merged.update(orf.get(sec) or {})
                    if merged:
                        orf[sec] = merged
                if orf:
                    stab["orfaos"] = orf
            o.clear()
            o.update(stab)

        report["docs"][did] = {
            "titulo": cur.get("titulo"),
            "base_escolhido": best_tag,
            "nodes": {"remapeados": node_map, "descartados": dropped_n},
            "edges": {"remapeados": e_map, "descartados": dropped_e},
            "overrides_descartados": dropped_ov,
            "fn_arestas_dangling": dangling,
            "done_apos": o["done"],
        }
        report["totais"]["nos_ok"] += len(node_map)
        report["totais"]["nos_descartados"] += len(dropped_n)
        report["totais"]["arestas_ok"] += len(e_map)
        report["totais"]["arestas_descartadas"] += len(dropped_e)
        report["totais"]["docs_reabertos"] += int(reopened)

    # relatório
    rep_path = VALID / f"remap_relatorio_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.json"
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"Relatório: {rep_path}")
    for did, r in report["docs"].items():
        if "erro" in r:
            print(f"  doc {did}: {r['erro']}")
            continue
        print(f"\n  doc {did} (base {r['base_escolhido']}) — {r['titulo'][:50] if r['titulo'] else ''}")
        print(f"    nós   : {len(r['nodes']['remapeados'])} ok, {len(r['nodes']['descartados'])} descartados")
        for x in r["nodes"]["descartados"]:
            print(f"       - {x}")
        print(f"    arestas: {len(r['edges']['remapeados'])} ok, {len(r['edges']['descartados'])} descartadas")
        for x in r["edges"]["descartados"]:
            print(f"       - {x}")
        if r["overrides_descartados"]:
            print(f"    overrides descartados: {r['overrides_descartados']}")
        if r["fn_arestas_dangling"]:
            print(f"    !! FN arestas com referência solta: {r['fn_arestas_dangling']}")
        if r["nodes"]["descartados"] or r["edges"]["descartados"]:
            print("    -> doc marcado pendente (done=false): revalidar os itens descartados")

    print("\n=== TOTAIS ===")
    for k, v in report["totais"].items():
        print(f"  {k}: {v}")

    if args.apply:
        out_path = args.out or args.anot
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        bak = out_path.with_name(out_path.stem + f".bak-remap-{stamp}" + out_path.suffix)
        shutil.copy2(out_path, bak)
        out["schema"] = 2
        try:
            out["base_arquivo"] = args.base.name
            out["base_sha256"] = chaves_estaveis.sha256_arquivo(args.base) if chaves_estaveis else None
        except Exception:
            pass
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nAPLICADO: {out_path}\nBACKUP  : {bak}")
    else:
        print("\n(dry-run — use --apply para gravar; backup automático)")


if __name__ == "__main__":
    sys.exit(main())
