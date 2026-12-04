#!/usr/bin/env python3
"""Mescla a re-extração dos 44 docs falhos SEM tocar nos 56 já extraídos.

Saída = os 56 entries originais com `ttl_ok=True` **verbatim** (objetos
copiados sem alteração), seguidos dos 44 entries do retry na ordem do
pending-44 (inclusive os que falharam de novo, para auditoria).

Por padrão faz DRY-RUN. Grava apenas com `--apply`.

Uso:
    python3 scripts/merge_retry44.py \
      --retry kg_outputs/val_qwen38.retry44.json \
      --out kg_outputs/val_qwen38.merged100.json \
      --freeze-manifest backups/congelamento_.../manifest.json \
      --apply
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "scripts"))
from retry44_comum import (  # noqa: E402
    canonical_hash, load_json, load_manifest, load_retry_entries,
    print_header, verify_manifest,
)

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(BASE_DIR), help="raiz do projeto (use /tmp nos testes)")
    ap.add_argument("--original", default="kg_outputs/val_qwen38.json")
    ap.add_argument("--pending", default="kg_outputs/val_qwen38.pending-44.json")
    ap.add_argument("--retry", required=True, help="saída do extrator (lista) ou pending-44 (dict com entries)")
    ap.add_argument("--out", required=True, help="novo arquivo mesclado; nunca use o original")
    ap.add_argument("--freeze-manifest", help="manifest de congelamento para conferir que nada foi mexido")
    ap.add_argument("--expect-ok", type=int, default=56)
    ap.add_argument("--expect-failed", type=int, default=44)
    ap.add_argument("--force", action="store_true", help="substituir --out se ele já existir")
    ap.add_argument("--apply", action="store_true", help="gravar de verdade (default = dry-run)")
    args = ap.parse_args()

    root = Path(args.root).resolve()

    def from_root(value: str) -> Path:
        p = Path(value)
        return (p if p.is_absolute() else root / p).resolve()

    original_path = from_root(args.original)
    pending_path = from_root(args.pending)
    out_path = from_root(args.out)
    if out_path == original_path:
        raise SystemExit("RECUSADO: --out não pode ser o arquivo original (os 56 devem ficar intactos).")

    if args.freeze_manifest:
        manifest = load_manifest(args.freeze_manifest)
        diffs = verify_manifest(manifest, root)
        if diffs:
            raise SystemExit("RECUSADO: congelamento divergiu:\n  " + "\n  ".join(diffs[:20]))

    original = load_json(original_path)
    if not isinstance(original, list):
        raise SystemExit("Original não é uma lista de entries.")

    ok = [copy.deepcopy(e) for e in original if e.get("ttl_ok")]
    failed = [e for e in original if not e.get("ttl_ok")]
    if len(ok) != args.expect_ok or len(failed) != args.expect_failed:
        raise SystemExit(
            f"RECUSADO: original tem {len(ok)} ok / {len(failed)} falhos; "
            f"esperado {args.expect_ok} / {args.expect_failed}."
        )
    ok_urls = [e["url"] for e in ok]
    if len(set(ok_urls)) != len(ok_urls):
        raise SystemExit("RECUSADO: URLs duplicadas entre os 56 ok.")

    pending = load_json(pending_path)
    pending_entries = pending.get("entries") if isinstance(pending, dict) else pending
    pending_urls = pending.get("urls") if isinstance(pending, dict) else None
    if not pending_urls:
        pending_urls = [e["url"] for e in pending_entries]
    pending_urls = list(pending_urls)
    failed_urls = [e["url"] for e in failed]
    if set(pending_urls) != set(failed_urls) or len(set(pending_urls)) != len(pending_urls):
        raise SystemExit(
            "RECUSADO: pending-44 não coincide com as falhas do original "
            f"(pending={len(set(pending_urls))}, falhas={len(set(failed_urls))})."
        )
    if set(pending_urls) & set(ok_urls):
        raise SystemExit("RECUSADO: pending contém URL que já estava entre os 56 ok.")

    retry_entries = load_retry_entries(args.retry)
    retry_urls = [e["url"] for e in retry_entries]
    if len(set(retry_urls)) != len(retry_urls):
        raise SystemExit("RECUSADO: retry tem URLs duplicadas.")
    if set(retry_urls) != set(pending_urls):
        missing = sorted(set(pending_urls) - set(retry_urls))
        extra = sorted(set(retry_urls) - set(pending_urls))
        raise SystemExit(
            "RECUSADO: retry não cobre exatamente as 44 URLs pendentes. "
            f"faltam={len(missing)} sobram={len(extra)}; "
            f"exemplos falta={missing[:2]} extra={extra[:2]}"
        )
    retry_by_url = {e["url"]: e for e in retry_entries}

    new_ok, new_failed = [], []
    for url in pending_urls:  # ordem do pending = ordem do split
        entry = copy.deepcopy(retry_by_url[url])
        if entry.get("ttl_ok"):
            valid, why = _turtle_valid(entry.get("turtle"))
            if not valid:
                raise SystemExit(f"RECUSADO: retry de {url} diz ttl_ok=True mas Turtle é inválido: {why}")
            new_ok.append(url)
        else:
            new_failed.append((url, entry.get("error", "sem erro registrado")))

    merged = ok + [copy.deepcopy(retry_by_url[u]) for u in pending_urls]

    # Prova de que os 56 primeiros não foram alterados.
    if canonical_hash(merged[: len(ok)]) != canonical_hash(ok):
        raise SystemExit("RECUSADO: os 56 entries mudaram ao montar a mesclagem.")

    print_header("Mesclagem segura (56 originais + 44 retry)")
    print(f"original:            {len(original)} entries ({len(ok)} ok / {len(failed)} falhos)")
    print(f"retry recebido:      {len(retry_entries)} entries")
    print(f"merged:              {len(merged)} entries")
    print(f"novos ttl_ok=True:   {len(new_ok)}")
    print(f"novos ttl_ok=False:  {len(new_failed)}")
    print(f"total ok no merged:  {len(ok) + len(new_ok)}")
    print(f"hash dos 56 originais (canonical): {canonical_hash(ok)}")
    print(f"hash do merged (canonical):        {canonical_hash(merged)}")
    if new_ok:
        print("primeiros novos ok:", new_ok[:3])
    if new_failed:
        print("falhas ainda abertas:", len(new_failed))
        for url, err in new_failed[:5]:
            print(f"  ! {url[:80]} -> {err}")

    if out_path.exists() and not args.force:
        raise SystemExit(f"RECUSADO: {out_path} já existe (use --force para substituir).")
    if not args.apply:
        print(f"\nDRY-RUN: nada gravado. Destino previsto: {out_path}")
        return

    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_path)
    print(f"\nGRAVADO: {out_path}")


def _turtle_valid(turtle):
    from retry44_comum import turtle_is_valid
    return turtle_is_valid(turtle)


if __name__ == "__main__":
    main()
