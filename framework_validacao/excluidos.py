#!/usr/bin/env python3
"""Registro de exclusões — documentos fora do escopo de fraude empresarial.

Um documento excluído aqui:

- nunca entra no ouro nem nas métricas (mesmo que esteja com done=true anotado);
- não é reprocessado em extrações futuras (`scripts/extractor_kg.py` pula esses URLs);
- aparece na ferramenta como "excluído — fora do escopo" (banner sempre visível),
  mas continua acessível (reversível pelo mesmo botão).

Chave de identidade = `url` (estável entre flat e KG / entre extrações futuras).
`id` é mantido como conveniência de referência. Nada é apagado — a desfaz exclusão
remove a entrada, mantendo o restante intacto.
"""
import json
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
EXCLUIDOS_JSON = BASE / "excluidos_fraude.json"


def load_exclusions() -> dict:
    try:
        data = json.loads(EXCLUIDOS_JSON.read_text(encoding="utf-8")) if EXCLUIDOS_JSON.exists() else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["version"] = 1
    data.setdefault("docs", [])
    if not isinstance(data["docs"], list):
        data["docs"] = []
    return data


def save_exclusions(data: dict) -> dict:
    docs = data.get("docs") or []
    payload = {"version": 1,
               "updated_at": datetime.now().isoformat(timespec="seconds"),
               "docs": docs}
    EXCLUIDOS_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def excluded_urls() -> set:
    return {str(d.get("url", "")).strip() for d in load_exclusions().get("docs", [])
            if isinstance(d, dict) and d.get("url")}


def toggle_doc(doc_id, url: str, title: str, excluido: bool) -> dict:
    data = load_exclusions()
    url = str(url or "").strip()
    if not url:
        return data
    docs = [d for d in data["docs"] if isinstance(d, dict)]
    if excluido:
        if not any(str(d.get("url", "")).strip() == url for d in docs):
            docs.append({
                "id": doc_id,
                "url": url,
                "title": str(title or "")[:300],
                "data": date.today().isoformat(),
            })
    else:
        docs = [d for d in docs if str(d.get("url", "")).strip() != url]
    data["docs"] = docs
    return save_exclusions(data)
