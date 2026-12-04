#!/usr/bin/env python3
"""Accuracy; Syntactic accuracy; Semantic accuracy (referência livro.txt) — simples.

Sem inventar. Reusa syntactic_accuracy + metricas_kg.

- Syntactic accuracy (ver syntactic_accuracy.py): 1 - invalid_values/total_values por
  propriedade; invalid != missing (missing=completeness). SHACL conforms reportado à parte.
- Semantic accuracy (livro.txt): valores representam o mundo real. Opção automática da
  referência = PRECISÃO do processo de geração + humano/gold. Nossa operacionalização:
    * semantic accuracy do modelo = PRECISÃO (P) contra ouro HUMANO (Régua A)  [metricas_kg]
    * semantic accuracy do OURO   = 1.0 (humano validou cada tripla; ouro construído sobre
      saída do modelo corrigida; não é reextração; não há 2a anotação independente)
    * conjunto NÃO validado por humano (ex.: teste2_70) => semantic accuracy NÃO calculável.
  Recall/faltante (completude) é separado; não entra em semantic accuracy aqui.
- Accuracy (guarda-chuva; livro.txt): syntactic + semantic (+ timeliness, NÃO implementada;
  user pediu 3; timeliness fora). accuracy global = semantic*syntactic? NÃO combinamos com
  fórmula inventada. Reportamos os dois + não inventamos número único de 'accuracy'.
  'NÃO há número de accuracy total sem definição; paramos.' (stop-and-ask se quiser combinar).

Uso:
  python3 validacao/accuracy.py --base validacao/grafo_base_kg.json \
     --anot validacao/anotacoes_kg_val.json --ouro-turtle validacao/grafo_ouro.ttl --shacl
"""
import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import syntactic_accuracy as sa  # noqa
import metricas_kg  # noqa

OUT_DEF = ("Accuracy=guarda-chuva; syntactic=1-invalid/total por propriedade; "
           "semantic=PRECISAO vs ouro humano (Régua A) + humano/gold; sem ouro humano=>nao calculavel; "
           "timeliness NAO implementada; sem fórmula inventada p/ combinar; NOTHING invented.")


def run(base_path, anot_path, ouro_turtle, shacl=False, excl=None):
    # syntactic (sobre RDF exportado; sem ouro_turtle, exporta temporario via metricas? usar so se passado)
    synt = None
    if ouro_turtle and Path(ouro_turtle).exists():
        synt = sa.analyze(Path(ouro_turtle).read_text(encoding="utf-8"), shacl=shacl)
        synt["arquivo"] = str(ouro_turtle)

    # semantic + P/R/F1 (metricas_kg ja existente; precision=semantic accuracy do modelo)
    m = metricas_kg.compute_metrics(somente_concluidos=True,
                                    base_path=base_path, anot_path=anot_path)
    mic = m["micro"]
    semantic = {
        "available": True,
        "definition": "livro.txt: semantic accuracy = real-world correctness; auto option = PRECISION + human/gold.",
        "semantic_accuracy_model_precision": round(mic["precisao"], 4),
        "semantic_accuracy_gold_human_verified": 1.0,
        "also_see_recall_separate": round(mic["recall"], 4),
        "f1_separate": round(mic["f1"], 4),
        "note": "P itself already measures semantic accuracy here; not a second invented number. P=semantic accuracy(model vs human gold). recall/F1 separate.",
    }
    accuracy = {
        "definition": OUT_DEF,
        "syntactic_accuracy_overall": synt["overall"]["syntactic_accuracy"] if synt else None,
        "semantic_accuracy_model": semantic["semantic_accuracy_model_precision"],
        "semantic_accuracy_gold": 1.0,
        "accuracy_total_combined_number": None,  # nao inventamos formula de combinacao
        "timeliness": "not implemented",
        "note_accuracy": "Accuracy guarda-chuva = syntactic + semantic (+timeliness); reportamos os dois; sem numero unico inventado.",
    }
    return {"definition": OUT_DEF,
            "syntactic_accuracy": synt,
            "semantic_accuracy": semantic,
            "accuracy": accuracy,
            "p_r_f1": {"micro": {"precision": round(mic["precisao"],4),
                                                      "recall": round(mic["recall"],4),
                                                      "f1": round(mic["f1"],4)},
                                            "macro_f1": round(m["macro"]["f1"],4),
                                            "docs": m["docs_avaliados"], "note": "P/R/F1 mantidos; semantic accuracy=P; "}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(BASE / "grafo_base_kg.json"))
    ap.add_argument("--anot", default=str(BASE / "anotacoes_kg_val.json"))
    ap.add_argument("--ouro-turtle", default=str(BASE / "grafo_ouro.ttl"))
    ap.add_argument("--shacl", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    res = run(args.base, args.anot, args.ouro_turtle, shacl=args.shacl)
    s = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(s, encoding="utf-8")
    # resumo curto + json
    print("SYNTACTIC accuracy overall:", res["accuracy"]["syntactic_accuracy_overall"])
    print("SEMANTIC accuracy (model precision vs human gold):", res["accuracy"]["semantic_accuracy_model"])
    print("SEMANTIC accuracy (gold human-verified):", res["accuracy"]["semantic_accuracy_gold"])
    print("ACCURACY combined number:", res["accuracy"]["accuracy_total_combined_number"], "(nao inventado)")
    print("P/R/F1:", res["p_r_f1"]["micro"])
    if res.get("syntactic_accuracy", {}).get("shacl"):
        print("SHACL conforms:", res["syntactic_accuracy"]["shacl"].get("conforms"),
              "violations:", res["syntactic_accuracy"]["shacl"].get("violations"))


if __name__ == "__main__":
    main()
