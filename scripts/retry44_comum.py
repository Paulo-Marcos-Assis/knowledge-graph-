#!/usr/bin/env python3
"""Utilitários compartilhados pelo fluxo seguro de re-extração dos 44 docs.

Nenhuma função aqui grava produção: apenas lê, compara e reporta.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def file_hashes(path: Path) -> dict:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return {"md5": md5.hexdigest(), "sha256": sha.hexdigest(), "bytes": Path(path).stat().st_size}


def canonical(obj) -> str:
    """Serialização estável para comparar estruturas sem depender de formatação."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def canonical_hash(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def load_json(path) -> dict | list:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_manifest(path) -> dict:
    return load_json(path)


def verify_manifest(manifest: dict, root: Path, only: list[str] | None = None) -> list[str]:
    """Devolve relatório de divergências; lista vazia = tudo intacto.

    `only` restringe a verificação a certos caminhos relativos (ex.: só o base).
    """
    root = Path(root).resolve()
    diffs = []
    wanted = set(only) if only else set(manifest.get("files") or {})
    for rel in sorted(wanted):
        expected = (manifest.get("files") or {}).get(rel)
        if expected is None:
            diffs.append(f"{rel}: ausente no manifesto")
            continue
        path = root / rel
        if not path.exists():
            diffs.append(f"{rel}: arquivo ausente")
            continue
        got = file_hashes(path)
        for algo in ("md5", "sha256"):
            if got[algo] != expected.get(algo):
                diffs.append(f"{rel}: {algo} esperado={expected.get(algo)} atual={got[algo]}")
    return diffs


def load_retry_entries(path) -> list[dict]:
    """Aceita lista pura (saída do extrator) ou dict com `entries` (pending-44)."""
    data = load_json(path)
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict) and isinstance(data.get("entries"), list):
        entries = data["entries"]
    else:
        raise SystemExit(f"Formato de retry não reconhecido: {path}")
    bad = [i for i, e in enumerate(entries) if not isinstance(e, dict) or not e.get("url")]
    if bad:
        raise SystemExit(f"Retry com entradas sem url nas posições: {bad[:10]}")
    return entries


def turtle_is_valid(turtle: str) -> tuple[bool, str]:
    if not isinstance(turtle, str) or not turtle.strip():
        return False, "turtle vazio"
    try:
        from rdflib import Graph
        Graph().parse(data=turtle, format="turtle")
        return True, ""
    except Exception as exc:  # rdflib lança vários tipos
        return False, str(exc)[:200]


def print_header(title: str) -> None:
    print("\n" + title)
    print("-" * len(title))
