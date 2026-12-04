#!/usr/bin/env python3
"""Merge seguro: atualiza APENAS o campo 'municipios' no base_processada.json
a partir de extracoes_llm.json, sem tocar nos demais campos (pessoas, cargo,
empresas, fraudes) nem nos veredictos já anotados em anotacoes.json."""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EXTRA = BASE / "validacao" / "extracoes_llm.json"
BASE_JSON = BASE / "validacao" / "base_processada.json"

def main():
    extracoes = json.loads(EXTRA.read_text(encoding="utf-8"))
    docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))

    atualizados = 0
    for d in docs:
        url = d.get("url", "")
        ext = extracoes.get(url)
        if ext is None:
            continue
        munic = ext.get("municipios", [])
        d["municipios"] = list(munic)
        atualizados += 1

    json.dump(docs, open(BASE_JSON, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"Merge concluido: {atualizados} documentos atualizados com 'municipios'")

if __name__ == "__main__":
    main()
