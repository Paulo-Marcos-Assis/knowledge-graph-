#!/usr/bin/env python3
"""Normalização canônica de `fr:nomeNormalizado` — regra única e reutilizável.

Regra (ontologia / MANUAL §5, item 10b do PLAN):
    MAIÚSCULAS, ASCII (sem acento), tokens separados por `_`, apenas [A-Z0-9_].

Importante: a canonicalização parte do **valor existente** de `nomeNormalizado`,
nunca do `label`. O modelo usa abreviações legítimas (CASAN, SAMAE_BRUSQUE,
FLOIANOPOLIS) que o label não preserva — derivar do label destruiria essas siglas.

Reuso:
    from nome_norm import canonical_nome_normalizado
    nn = canonical_nome_normalizado("Beatriz Ribas")      # -> "BEATRIZ_RIBAS"

CLI:
    python3 validacao/nome_norm.py --check     # relatório; não escreve nada
    python3 validacao/nome_norm.py --apply     # corrige os dois JSONs no lugar (backup automático)
    python3 validacao/nome_norm.py --self-test # testes da função

O conversor `scripts/kg_para_grafojson.py` aplica a mesma função nos nós do
modelo; o formulário FN da UI (`grafo.js`) tem o espelho em JavaScript.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
ANOT = BASE / "anotacoes_kg_val.json"
GRAFO_BASE = BASE / "grafo_base_kg.json"

# Transliterações que o NFKD não cobre (nomes estrangeiros esporádicos).
_EXTRA = str.maketrans({
    "ø": "O", "Ø": "O", "æ": "AE", "Æ": "AE", "œ": "OE", "Œ": "OE",
    "đ": "D", "Đ": "D", "ł": "L", "Ł": "L", "ß": "SS", "þ": "TH", "Þ": "TH",
})


def canonical_nome_normalizado(value, maxlen: int | None = None) -> str:
    """Canoniza um `nomeNormalizado` para [A-Z0-9_] (idempotente).

    maxlen=None (padrão) não trunca: títulos de Noticia passam de 80 caracteres
    e truncar no meio de palavra criaria colisões. Entidades ficam bem curtas.
    """
    s = str(value or "").translate(_EXTRA)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.upper()
    s = re.sub(r"[^A-Z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if maxlen:
        s = s[:maxlen].rstrip("_")
    return s


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _iter_base_nodes(path: Path):
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    for doc_id, doc in (data.get("docs") or {}).items():
        for node in doc.get("nodes") or []:
            yield doc_id, node


def _iter_fn_nodes(path: Path):
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    for doc_id, doc in (data.get("docs") or {}).items():
        for node in doc.get("added_nodes") or []:
            yield doc_id, node


def _report(label: str, pairs) -> int:
    diffs = []
    for doc_id, node in pairs:
        old = node.get("nomeNormalizado") or ""
        new = canonical_nome_normalizado(old)
        if old and old != new:
            diffs.append((doc_id, node.get("type", "?"), old, new))
    print(f"{label}: {len(diffs)} divergência(s)")
    for doc_id, typ, old, new in diffs:
        print(f"  doc {doc_id:>4} {typ:<16} {old}")
        print(f"                 -> {new}")
    return len(diffs)


def check() -> int:
    total = _report("grafo_base_kg.json (nós do modelo)", _iter_base_nodes(GRAFO_BASE))
    total += _report("anotacoes_kg_val.json (nós FN)", _iter_fn_nodes(ANOT))
    return total


def _apply_file(path: Path, bucket: str, label: str) -> int:
    if not path.exists():
        print(f"não existe: {path}", file=sys.stderr)
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = 0
    for doc in (data.get("docs") or {}).values():
        for node in doc.get(bucket) or []:
            old = node.get("nomeNormalizado") or ""
            new = canonical_nome_normalizado(old)
            if old and old != new:
                node["nomeNormalizado"] = new
                changed += 1
    if not changed:
        print(f"{path.name} ({label}): nada a corrigir")
        return 0
    backup = path.with_name(f"{path.stem}.bak-nome-{date.today().isoformat()}{path.suffix}")
    if not backup.exists():
        backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"backup: {backup.name}")
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))
    print(f"{path.name} ({label}): {changed} nome(s) normalizado(s) corrigido(s)")
    return changed


def apply_all() -> int:
    """Normaliza os dois arquivos no lugar (preserva ids/ordem; não regenera nada)."""
    _apply_file(GRAFO_BASE, "nodes", "nós do modelo")
    _apply_file(ANOT, "added_nodes", "nós FN")
    return 0


def self_test() -> int:
    casos = [
        ("Beatriz Ribas", "BEATRIZ_RIBAS"),
        ("DELEGADA DA DELEGACIA DE REPRESSÃO A CRIMES AMBIENTAIS",
         "DELEGADA_DA_DELEGACIA_DE_REPRESSAO_A_CRIMES_AMBIENTAIS"),
        ("GOLPE_DO_FALSO_PAGAMENTO_POR_MEIO_DA_Maquinas_de_cartao",
         "GOLPE_DO_FALSO_PAGAMENTO_POR_MEIO_DA_MAQUINAS_DE_CARTAO"),
        ("  Gomes & Gomes  ", "GOMES_GOMES"),
        ("CASAN", "CASAN"),
        ("__a__b__", "A_B"),
        ("", ""),
        (None, ""),
        ("Søren Æbelø", "SOREN_AEBELO"),
    ]
    falhas = []
    for entrada, esperado in casos:
        obtido = canonical_nome_normalizado(entrada)
        if obtido != esperado:
            falhas.append((entrada, esperado, obtido))
    # idempotência
    for entrada, _ in casos:
        uma = canonical_nome_normalizado(entrada)
        if canonical_nome_normalizado(uma) != uma:
            falhas.append((entrada, "idempotente", uma))
    if falhas:
        print("FALHAS:")
        for f in falhas:
            print("  ", f)
        return 1
    print(f"self-test OK ({len(casos)} casos + idempotência)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="só relatar divergências")
    ap.add_argument("--apply", action="store_true", help="corrigir anotacoes_kg_val.json")
    ap.add_argument("--self-test", action="store_true", help="testar a função")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.apply:
        return apply_all()
    check()  # diagnóstico: sempre sai com 0 (não é portão de CI)
    return 0


if __name__ == "__main__":
    sys.exit(main())
