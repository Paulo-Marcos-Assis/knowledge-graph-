#!/usr/bin/env python3
"""Merge anotações.json into base_processada.json - versão corrigida"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
BASE_JSON = BASE / "validacao" / "base_processada.json"
ANOT_JSON = BASE / "validacao" / "anotacoes.json"
BACKUP_JSON = BASE / "validacao" / "base_processada.json.backup"

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

def merge_doc(base_doc: dict, anot_doc: dict) -> dict:
    """Aplica veredictos e itens adicionados mantendo alinhamento pessoas-cargos."""
    if not anot_doc:
        return base_doc
    
    merged = base_doc.copy()
    verdicts = anot_doc.get("verdicts", {}) or {}
    added = anot_doc.get("added", {}) or {}
    
    # --- Atributos simples (empresas, municipios, fraudes) ---
    for attr in ["empresas", "municipios", "fraudes"]:
        base_list = list(merged.get(attr, []))
        attr_verdicts = verdicts.get(attr, {}) or {}
        attr_added = added.get(attr, []) or []
        
        # Remove incorrect
        to_remove = {int(k) if isinstance(k, str) else k 
                     for k, v in attr_verdicts.items() if v == "incorrect"}
        
        filtered = [item for i, item in enumerate(base_list) if i not in to_remove]
        
        # Adiciona novos (sem duplicatas)
        for item in attr_added:
            if item not in filtered:
                filtered.append(item)
        
        merged[attr] = filtered
    
    # --- Pessoas + Cargos (alinhados por índice) ---
    base_pessoas = list(merged.get("pessoas", []))
    base_cargos = list(merged.get("cargo", []))
    
    pess_verdicts = verdicts.get("pessoas", {}) or {}
    pess_added = added.get("pessoas", []) or []
    cargo_verdicts = verdicts.get("cargo", {}) or {}
    cargo_added = added.get("cargo", []) or []
    
    # Remove pessoas incorrect
    pess_remove = {int(k) if isinstance(k, str) else k 
                   for k, v in pess_verdicts.items() if v == "incorrect"}
    
    # Remove cargos incorrect (índice original)
    cargo_remove = {int(k) if isinstance(k, str) else k 
                    for k, v in cargo_verdicts.items() if v == "incorrect"}
    
    # Filtra pessoas mantendo ordem
    filtered_pessoas = [p for i, p in enumerate(base_pessoas) if i not in pess_remove]
    
    # Para cargos: mantém apenas os de pessoas que não foram removidas
    # Cria lista de cargos alinhada às pessoas filtradas
    aligned_cargos = []
    for orig_idx in range(len(base_pessoas)):
        if orig_idx not in pess_remove:
            cargo = base_cargos[orig_idx] if orig_idx < len(base_cargos) else ""
            aligned_cargos.append(cargo)
    
    # Remove cargos marcados incorrect (pelo índice alinhado)
    final_cargos = [c for i, c in enumerate(aligned_cargos) if i not in cargo_remove]
    
    # Preenche cargos vazios com os adicionados (em ordem)
    # Estratégia: itera pessoas e preenche cargo vazio com próximo da lista added
    added_idx = 0
    for i in range(len(final_cargos)):
        if not final_cargos[i].strip() and added_idx < len(cargo_added):
            final_cargos[i] = cargo_added[added_idx]
            added_idx += 1
    
    # Se sobraram cargos adicionados, adiciona ao final (novas pessoas)
    while added_idx < len(cargo_added):
        final_cargos.append(cargo_added[added_idx])
        added_idx += 1
    
    # Adiciona pessoas novas (sem cargo ou com cargo se houver)
    for p in pess_added:
        if p not in filtered_pessoas:
            filtered_pessoas.append(p)
            # Se tem cargo adicionado sobrando, usa
            if added_idx < len(cargo_added):
                final_cargos.append(cargo_added[added_idx])
                added_idx += 1
            else:
                final_cargos.append("")
    
    # Garante mesmo tamanho
    max_len = max(len(filtered_pessoas), len(final_cargos))
    filtered_pessoas += [""] * (max_len - len(filtered_pessoas))
    final_cargos += [""] * (max_len - len(final_cargos))
    
    merged["pessoas"] = filtered_pessoas
    merged["cargo"] = final_cargos
    
    return merged

def main():
    print("Carregando base_processada.json...")
    base_docs = load_json(BASE_JSON)
    print(f"  {len(base_docs)} documentos")
    
    print("Carregando anotacoes.json...")
    anot = load_json(ANOT_JSON)
    anot_docs = anot.get("docs", {})
    print(f"  {len(anot_docs)} documentos com anotações")
    
    # Backup
    print("Criando backup...")
    save_json(BACKUP_JSON, base_docs)
    print(f"  Backup salvo")
    
    # Merge
    alterados = 0
    for base_doc in base_docs:
        doc_id = str(base_doc.get("id", ""))
        if doc_id in anot_docs:
            anot_doc = anot_docs[doc_id]
            if anot_doc.get("verdicts") or anot_doc.get("added"):
                original = {k: list(v) for k, v in base_doc.items() if k in ["pessoas", "cargo", "empresas", "municipios", "fraudes"]}
                merged = merge_doc(base_doc, anot_doc)
                changed = any(
                    merged.get(k, []) != original.get(k, [])
                    for k in ["pessoas", "cargo", "empresas", "municipios", "fraudes"]
                )
                if changed:
                    base_doc.update(merged)
                    alterados += 1
                    print(f"  Doc {doc_id}: ATUALIZADO")
    
    print(f"\nSalvando ({alterados} documentos alterados)...")
    save_json(BASE_JSON, base_docs)
    print("Concluído!")

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

if __name__ == "__main__":
    main()
