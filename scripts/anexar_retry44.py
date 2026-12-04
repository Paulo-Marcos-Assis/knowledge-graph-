#!/usr/bin/env python3
"""Anexa ao grafo_base_kg.json somente os docs NOVOS da re-extração.

Regras de segurança:
  - os 56 docs atuais são comparados objeto a objeto e permanecem idênticos;
  - novos docs entram no FIM do objeto `docs`;
  - nada é escrito em `anotacoes_kg_val.json`, `anotacoes.json` ou `base_processada.json`;
  -IDs/IRIs duplicados com o base atual abortam (chaves estáveis não podem colidir);
  - por padrão é DRY-RUN; grava apenas com `--apply` e cria backup automático.

Uso:
    python3 scripts/anexar_retry44.py \
      --converted /tmp/.../grafo_from_merged.json \
      --freeze-manifest backups/congelamento_.../manifest.json \
      --apply
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "scripts"))
from retry44_comum import (  # noqa: E402
    canonical_hash, file_hashes, load_json, load_manifest,
    print_header, verify_manifest,
)

PROTECTED_ANOT = ["validacao/anotacoes_kg_val.json", "validacao/anotacoes.json",
                  "validacao/anotacoes_kg.json", "validacao/base_processada.json",
                  "validacao/excluidos_fraude.json"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(BASE_DIR), help="raiz do projeto (use /tmp nos testes)")
    ap.add_argument("--base", default="validacao/grafo_base_kg.json")
    ap.add_argument("--converted", required=True, help="saída do kg_para_grafojson.py sobre o merged")
    ap.add_argument("--out", help="destino; default = o próprio --base (append in-place)")
    ap.add_argument("--freeze-manifest", help="obrigatório com --apply; valida que nada foi mexido")
    ap.add_argument("--expect-original-docs", type=int, default=56)
    ap.add_argument("--expect-new", type=int, help="número esperado de docs novos (ex.: retry ok)")
    ap.add_argument("--backup-dir", help="diretório de backup; default = backups/anexo44_<timestamp>")
    ap.add_argument("--force", action="store_true", help="substituir --out se ele já existir e for diferente do base")
    ap.add_argument("--apply", action="store_true", help="gravar de verdade (default = dry-run)")
    args = ap.parse_args()

    root = Path(args.root).resolve()

    def from_root(value: str) -> Path:
        p = Path(value)
        return (p if p.is_absolute() else root / p).resolve()

    base_path = from_root(args.base)
    converted_path = from_root(args.converted)
    out_path = from_root(args.out) if args.out else base_path

    if args.apply and not args.freeze_manifest:
        raise SystemExit("RECUSADO: --apply exige --freeze-manifest (protege as anotações humanas).")

    manifest = None
    if args.freeze_manifest:
        manifest = load_manifest(args.freeze_manifest)
        diffs = verify_manifest(manifest, root)
        if diffs:
            raise SystemExit("RECUSADO: congelamento divergiu antes do anexo:\n  " + "\n  ".join(diffs[:20]))

    base = load_json(base_path)
    converted = load_json(converted_path)
    if not isinstance(base, dict) or not isinstance(base.get("docs"), dict):
        raise SystemExit("Base inválida: esperado objeto com `docs`.")
    if not isinstance(converted, dict) or not isinstance(converted.get("docs"), dict):
        raise SystemExit("Convertido inválido: esperado objeto com `docs`.")

    docs = base["docs"]
    if len(docs) != args.expect_original_docs:
        raise SystemExit(
            f"RECUSADO: base tem {len(docs)} docs, esperado {args.expect_original_docs}."
        )
    original_snapshot = copy.deepcopy(docs)

    known_ids = set(docs)
    known_urls = {d.get("url") for d in docs.values() if isinstance(d, dict)}
    known_node_ids, known_node_iris, known_edge_ids = set(), set(), set()
    for d in docs.values():
        for n in d.get("nodes") or []:
            if not isinstance(n, dict):
                continue
            if n.get("id"):
                known_node_ids.add(n["id"])
            if n.get("iri"):
                known_node_iris.add(n["iri"])
        for e in d.get("edges") or []:
            if isinstance(e, dict) and e.get("id"):
                known_edge_ids.add(e["id"])

    new_docs = []
    problems = []
    for doc_id, doc in converted["docs"].items():
        if doc_id in known_ids:
            if isinstance(doc, dict) and doc.get("url") and doc.get("url") != docs[doc_id].get("url"):
                problems.append(f"doc {doc_id}: já existe no base mas com URL diferente")
            continue  # NUNCA substituir doc existente
        if not isinstance(doc, dict):
            problems.append(f"doc {doc_id}: não é objeto")
            continue
        if doc.get("url") in known_urls:
            problems.append(f"doc {doc_id}: URL já existe no base ({doc.get('url')})")
        local_node_ids = set()
        local_iris = set()
        local_edge_ids = set()
        for n in doc.get("nodes") or []:
            if not isinstance(n, dict):
                problems.append(f"doc {doc_id}: nó não é objeto")
                continue
            nid, iri = n.get("id"), n.get("iri")
            if nid in known_node_ids or nid in local_node_ids:
                problems.append(f"doc {doc_id}: nó {nid} colide com id existente")
            if iri and (iri in known_node_iris or iri in local_iris):
                problems.append(f"doc {doc_id}: IRI colide com outro nó: {iri}")
            if nid:
                local_node_ids.add(nid)
            if iri:
                local_iris.add(iri)
        for e in doc.get("edges") or []:
            if not isinstance(e, dict):
                problems.append(f"doc {doc_id}: aresta não é objeto")
                continue
            eid = e.get("id")
            if eid in known_edge_ids or eid in local_edge_ids:
                problems.append(f"doc {doc_id}: aresta {eid} colide com id existente")
            if eid:
                local_edge_ids.add(eid)
            for ponta in (e.get("s"), e.get("o")):
                if ponta not in local_node_ids:
                    problems.append(f"doc {doc_id}: aresta {eid} aponta para nó fora do doc ({ponta})")
        new_docs.append((str(doc_id), copy.deepcopy(doc)))
        known_urls.add(doc.get("url"))

    if problems:
        raise SystemExit("RECUSADO: problemas estruturais nos novos docs:\n  " + "\n  ".join(problems[:30]))
    if args.expect_new is not None and len(new_docs) != args.expect_new:
        raise SystemExit(
            f"RECUSADO: {len(new_docs)} docs novos, esperado {args.expect_new}."
        )
    if not new_docs:
        print_header("Append 0 docs — nada a fazer")
        print("Nenhum documento novo encontrado; base permanece intacto.")
        return

    # Ordem:STRUTURA FINAL = 56 originais (idênticos) + novos no fim.
    out_obj = copy.deepcopy(base)
    for doc_id, doc in new_docs:
        out_obj["docs"][doc_id] = doc
    out_obj.setdefault("meta", {})["append"] = {
        "appended_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(converted_path),
        "source_sha256": file_hashes(converted_path)["sha256"],
        "docs_added": len(new_docs),
        "original_docs_preserved": len(original_snapshot),
        "base_sha256_before": file_hashes(base_path)["sha256"],
    }

    expected_order = list(original_snapshot) + [d[0] for d in new_docs]
    if list(out_obj["docs"]) != expected_order:
        raise SystemExit("RECUSADO: ordem final dos docs não é 'originais + novos'.")
    for doc_id, snap in original_snapshot.items():
        if out_obj["docs"][doc_id] != snap:
            raise SystemExit(f"RECUSADO: doc original {doc_id} mudou durante o anexo.")

    serialized = json.dumps(out_obj, ensure_ascii=False, indent=1)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    print_header("Append seguro ao grafo_base_kg.json")
    print(f"base original:       {len(original_snapshot)} docs | sha256={file_hashes(base_path)['sha256']}")
    print(f"convertido:          {len(converted['docs'])} docs | sha256={file_hashes(converted_path)['sha256']}")
    print(f"novos docs:          {len(new_docs)}")
    print("ids novos:", [d[0] for d in new_docs])
    print(f"colisões IRI/id:     0")
    print(f"hash do JSON final:  {digest}")
    print("56 originais:        idênticos (objeto a objeto)")
    if manifest:
        diffs = verify_manifest(manifest, root, PROTECTED_ANOT)
        print("anotações protegidas:", "intactas" if not diffs else "DIVERGIRAM: " + "; ".join(diffs))

    if out_path.exists() and out_path != base_path and not args.force:
        raise SystemExit(f"RECUSADO: {out_path} já existe (use --force).")
    if not args.apply:
        print(f"\nDRY-RUN: nada gravado. Destino previsto: {out_path}")
        return

    backup_dir = Path(args.backup_dir).resolve() if args.backup_dir else (
        root / "backups" / f"anexo44_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
    )
    if backup_dir.exists() and any(backup_dir.iterdir()):
        raise SystemExit(f"RECUSADO: {backup_dir} já existe e não está vazio.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(base_path, backup_dir / base_path.name)
    for rel in PROTECTED_ANOT:
        src = root / rel
        if src.exists():
            dst = backup_dir / Path(rel).name
            shutil.copy2(src, dst)
    print(f"Backup criado: {backup_dir}")

    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(serialized, encoding="utf-8")
    os.chmod(tmp, base_path.stat().st_mode)
    tmp.replace(out_path)

    final = load_json(out_path)
    if len(final["docs"]) != len(original_snapshot) + len(new_docs):
        raise SystemExit("ERRO pós-gravação: contagem de docs inesperada.")
    for doc_id, snap in original_snapshot.items():
        if final["docs"][doc_id] != snap:
            raise SystemExit(f"ERRO pós-gravação: doc original {doc_id} mudou.")
    if manifest:
        diffs = verify_manifest(manifest, root, PROTECTED_ANOT)
        if diffs:
            raise SystemExit("ERRO pós-gravação: anotações protegidas mudaram:\n  " + "\n  ".join(diffs))
    print(f"GRAVADO: {out_path}")
    print(f"novo md5: {file_hashes(out_path)['md5']} | novo sha256: {file_hashes(out_path)['sha256']}")


if __name__ == "__main__":
    main()
