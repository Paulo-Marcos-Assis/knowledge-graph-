#!/usr/bin/env python3
"""Splits reprodutíveis (seed 42, achatamento máx-mín de portais).

Regra de seleção (evita majoritário nos 2 gigantes ndmais/icl, total 76% do corpus):
  1. Excluir: few-shot (6 docs) e os 2 Botuverá;
  2. Cada portal recebe inicialmente 13 docs (cota base mínima);
  3. Docs sobrando são distribuídos, um a um, para o portal com maior estoque
     ainda não consumido;
  4. Ordem dos dictinários é preservada por ordem alfabética (seed 42 no shuffle final).

Saída:
  Datasets/splits/split_val.json  (100)
  Datasets/splits/split_test.json (100)
  Datasets/splits/split_pool.json (100)
  Datasets/splits/estratificacao_300.json
"""
import json
import random
import csv
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
CSV = BASE_DIR / "Datasets" / "DF_COMPANIES_CLEAN.csv"
OUT_DIR = BASE_DIR / "Datasets" / "splits"
FEWSHOT = BASE_DIR / "Datasets" / "few_shot_final.json"
SEED = 42
N_TOTAL = 300
N_VAL, N_TEST, N_POOL = 100, 100, 100
BASE_QUOTA = 13


def fewshot_urls():
    return {d["url"] for d in json.loads(FEWSHOT.read_text(encoding="utf-8"))}


def portal_of(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def main():
    with CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    excl = fewshot_urls() | {
        "https://www.mpsc.mp.br/noticias/ex-prefeito-de-botuvera-e-mais-quatro-pessoas-sao-condenados-por-fraude-a-licitacao-",
        "https://omunicipio.com.br/ex-prefeito-de-botuvera-e-outros-seis-sao-condenados-por-fraude-a-licitacao/",
    }
    cand = [r for r in rows if r["url"].lower() not in {u.lower() for u in excl}]
    print(f"total={len(rows)} | excluídos={len(rows) - len(cand)} (fewshot+botuverá) | candidatos={len(cand)}")

    by_portal = {}
    for r in cand:
        by_portal.setdefault(portal_of(r["url"]), []).append(r)
    for p in by_portal:
        by_portal[p].sort(key=lambda r: r["url"])   # ordem estável

    rng = random.Random(SEED)
    for p in by_portal:
        rng.shuffle(by_portal[p])

    # fase 1: cota base 13
    picked = {}
    for p, items in by_portal.items():
        picked[p] = items[:BASE_QUOTA]
    remaining = N_TOTAL - sum(len(v) for v in picked.values())

    # fase 2: round-robin — cada portal recebe 1 doc por rodada (maior disponibilidade primeiro)
    order = sorted(by_portal, key=lambda p: -len(by_portal[p]))
    while remaining > 0:
        progress = False
        for p in order:
            if remaining <= 0:
                break
            if len(picked[p]) < len(by_portal[p]):
                picked[p].append(by_portal[p][len(picked[p])])
                remaining -= 1
                progress = True
        if not progress:
            break

    chosen = [r for items in picked.values() for r in items]
    per_domain = Counter(portal_of(r["url"]) for r in chosen)
    print(f"selecionados={len(chosen)} | portais={len(per_domain)}")
    for p, n in per_domain.most_common():
        print(f"  {n:4d}  {p}")

    # shuffle + divisão
    rng2 = random.Random(SEED)
    rng2.shuffle(chosen)
    idx = {r["url"]: i for i, r in enumerate(rows)}

    val = chosen[:N_VAL]
    test = chosen[N_VAL:N_VAL + N_TEST]
    pool = chosen[N_VAL + N_TEST:N_VAL + N_TEST + N_POOL]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, split in [("val", val), ("test", test), ("pool", pool)]:
        docs = [{
            "id": idx[r["url"]],
            "url": r["url"],
            "title": r["title"],
            "date": r.get("date_publication") or "",
            "text": r["text"],
            "portal": portal_of(r["url"]),
        } for r in split]
        (OUT_DIR / f"split_{name}.json").write_text(json.dumps(docs, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"split_{name}.json: {len(docs)} docs")

    (OUT_DIR / "estratificacao_300.json").write_text(
        json.dumps({"seed": SEED, "total": len(chosen), "por_portal": dict(per_domain),
                    "excluded": sorted(excl)}, ensure_ascii=False, indent=2),
        encoding="utf-8")


if __name__ == "__main__":
    main()
