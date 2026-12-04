#!/usr/bin/env python3
"""Congela (backup + manifest) os artefatos protegidos antes de uma re-extração.

Nunca sobrescreve um congelamento anterior: cada execução cria um diretório
novo com timestamp. O manifesto registra md5, sha256 e tamanho de cada arquivo,
além de contagens úteis (extração, base KG, anotações).

Uso:
    python3 scripts/congelar_validacao.py
    python3 scripts/congelar_validacao.py --label 2026-11-25_retry44
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

PROTECTED = [
    "kg_outputs/val_qwen38.json",
    "kg_outputs/val_qwen38.pending-44.json",
    "Datasets/splits/split_val.json",
    "validacao/grafo_base_kg.json",
    "validacao/anotacoes_kg_val.json",
    "validacao/anotacoes.json",
    "validacao/anotacoes_kg.json",
    "validacao/base_processada.json",
    "validacao/excluidos_fraude.json",
]


def hashes(path: Path) -> dict:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return {"md5": md5.hexdigest(), "sha256": sha.hexdigest(), "bytes": path.stat().st_size}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(BASE_DIR), help="raiz do projeto (útil para testes em /tmp)")
    ap.add_argument("--out-dir", help="diretório do congelamento (default: backups/congelamento_<label>)")
    ap.add_argument("--label", help="rótulo curto; default = timestamp UTC-ish local")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    label = args.label or datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else root / "backups" / f"congelamento_{label}"
    out_dir = out_dir.resolve()
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"RECUSADO: {out_dir} já existe e não está vazio (congelamento anterior preservado).")

    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "label": label,
        "root": str(root),
        "purpose": "congelamento antes da re-extração dos 44 docs que falharam no CEOS",
        "files": {},
        "counts": {},
    }

    missing = [rel for rel in PROTECTED if not (root / rel).exists()]
    if missing:
        raise SystemExit("Arquivos protegidos ausentes: " + ", ".join(missing))

    for rel in PROTECTED:
        src = root / rel
        info = hashes(src)
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        # confirma que a cópia é idêntica antes de registrar
        if hashes(dst)["sha256"] != info["sha256"]:
            raise SystemExit(f"Falha de cópia (sha diferente): {rel}")
        manifest["files"][rel] = info

    extraction = json.loads((root / "kg_outputs/val_qwen38.json").read_text(encoding="utf-8"))
    manifest["counts"]["extraction_total"] = len(extraction)
    manifest["counts"]["extraction_ok"] = sum(1 for e in extraction if e.get("ttl_ok"))
    manifest["counts"]["extraction_failed"] = sum(1 for e in extraction if not e.get("ttl_ok"))

    base = json.loads((root / "validacao/grafo_base_kg.json").read_text(encoding="utf-8"))
    manifest["counts"]["grafo_base_docs"] = len(base.get("docs") or {})
    manifest["counts"]["grafo_base_nodes"] = sum(len(d.get("nodes") or []) for d in base["docs"].values())
    manifest["counts"]["grafo_base_edges"] = sum(len(d.get("edges") or []) for d in base["docs"].values())

    anot = json.loads((root / "validacao/anotacoes_kg_val.json").read_text(encoding="utf-8"))
    docs = anot.get("docs") or {}
    manifest["counts"]["anot_docs"] = len(docs)
    manifest["counts"]["anot_done"] = sum(1 for a in docs.values() if isinstance(a, dict) and a.get("done"))
    manifest["counts"]["anot_verdicts_nodes"] = sum(
        len(a.get("verdicts_nodes") or {}) for a in docs.values() if isinstance(a, dict)
    )
    manifest["counts"]["anot_verdicts_edges"] = sum(
        len(a.get("verdicts_edges") or {}) for a in docs.values() if isinstance(a, dict)
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Congelamento criado: {out_dir}")
    print(f"Manifesto: {manifest_path}")
    print("Arquivos:", len(manifest["files"]), "| contagens:", json.dumps(manifest["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
