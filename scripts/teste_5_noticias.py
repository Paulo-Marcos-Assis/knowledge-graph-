#!/usr/bin/env python3
"""Teste parcial: extrai pessoas/empresas/fraudes nas 5 primeiras notícias e compara com base_processada.json."""

import json
import csv
from pathlib import Path
from extractor_ie_companies import FeatureExtractor

BASE = Path(__file__).resolve().parent.parent
INPUT_CSV = BASE / "DF_COMPANIES_CLEAN.csv"
BASE_JSON = BASE / "validacao" / "base_processada.json"

def ler_csv(caminho, n=5):
    linhas = []
    with open(caminho, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader):
            if i >= n:
                break
            linhas.append(row)
    return linhas

def carregar_base():
    with open(BASE_JSON, encoding="utf-8") as f:
        return json.load(f)

def main():
    linhas = ler_csv(INPUT_CSV, 5)
    base = carregar_base()
    base_por_id = {d["id"]: d for d in base}

    extrator = FeatureExtractor()

    total_tp = total_fp = total_fn = 0

    print("=" * 80)
    print("TESTE PARCIAL - 5 primeiras notícias")
    print("=" * 80)

    for i, row in enumerate(linhas):
        texto = row.get("text") or row.get("title") or ""
        doc_id = i  # índice sequencial do CSV limpo
        doc_base = base_por_id.get(doc_id, {})

        print(f"\n--- Notícia {i+1} (id={doc_id}) ---")
        print(f"Título: {row.get('title', '')[:90]}")

        # Extração do LLM
        try:
            resultado = extrator.extract(texto)
        except Exception as e:
            print(f"ERRO na extração: {e}")
            continue

        # Ground truth do modelo original
        gt_pessoas = set(doc_base.get("pessoas", []))
        gt_empresas = set(doc_base.get("empresas", []))
        gt_fraudes = set(doc_base.get("fraudes", []))

        llm_pessoas = set(resultado.get("pessoas", []))
        llm_empresas = set(resultado.get("empresas", []))
        llm_fraudes = set(resultado.get("fraudes", []))

        # Comparação simples (exata)
        for nome_attr, llm_set, gt_set in [
            ("pessoas", llm_pessoas, gt_pessoas),
            ("empresas", llm_empresas, gt_empresas),
            ("fraudes", llm_fraudes, gt_fraudes),
        ]:
            tp = len(llm_set & gt_set)
            fp = len(llm_set - gt_set)
            fn = len(gt_set - llm_set)
            total_tp += tp
            total_fp += fp
            total_fn += fn

            print(f"\n  {nome_attr.upper()}:")
            print(f"    Modelo original (base): {sorted(gt_set) if gt_set else '[]'}")
            print(f"    LLM extraiu:            {sorted(llm_set) if llm_set else '[]'}")
            print(f"    TP={tp}  FP={fp}  FN={fn}")

    print("\n" + "=" * 80)
    print(f"RESUMO GERAL (5 notícias): TP={total_tp}  FP={total_fp}  FN={total_fn}")
    if total_tp + total_fp > 0:
        precisao = total_tp / (total_tp + total_fp)
    else:
        precisao = 0.0
    if total_tp + total_fn > 0:
        recall = total_tp / (total_tp + total_fn)
    else:
        recall = 0.0
    f1 = 2 * precisao * recall / (precisao + recall) if (precisao + recall) > 0 else 0.0
    print(f"Precisão={precisao:.3f}  Recall={recall:.3f}  F1={f1:.3f}")
    print("=" * 80)

if __name__ == "__main__":
    main()
