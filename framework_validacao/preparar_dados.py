#!/usr/bin/env python3
"""Prepara o CSV bruto para a ferramenta de validacao (base_processada.json)."""
import ast
import json
import re
import sys
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
DATASETS = BASE.parent / "Datasets"

# Configuration: paths to CSV files
CLEAN_CSV = DATASETS / "DF_COMPANIES_CLEAN_clean.csv"
RAW_CSV = DATASETS / "DF_COMPANIES.csv"
OUT = BASE / "base_processada.json"
ANOT_OUT = BASE / "anotacoes.json"

ATTRS = ["empresas", "pessoas", "fraudes"]


def split_top_level(text: str, seps: str = ",;") -> list[str]:
    """Divide texto nos separadores seps, ignorando o que esta entre () [] ou aspas."""
    parts, buf, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if ch in seps and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def clean_item(s: str) -> str:
    s = s.strip().strip("\"'").strip()
    s = re.sub(r"\s+", " ", s).strip(" .;,-")
    return s


def parse_list_literal(raw: str):
    """Tenta interpretar 'Python list' -> lista de str ou de dicts."""
    try:
        val = ast.literal_eval(raw)
    except Exception:
        return None
    if isinstance(val, (list, tuple)):
        return list(val)
    return None


DICT_RE = re.compile(r"\{'name':\s*'(.*?)',\s*'role':\s*'(.*?)'\}")


def parse_entidades(raw, com_papel: bool = False) -> list[str]:
    """Retorna lista de itens a partir da string bruta de empresa(s)/pessoa(s)."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return []
    raw = str(raw).strip()
    if not raw or raw.lower() in ("nan", "[]", "none", "''", '""'):
        return []

    items: list[str] = []

    # Formato lista Python
    if raw.startswith("[") and raw.endswith("]"):
        val = parse_list_literal(raw)
        if val is not None:
            for x in val:
                if isinstance(x, str):
                    items.append(x)
                elif isinstance(x, dict):
                    name = x.get("name") or x.get("nome") or ""
                    role = x.get("role") or x.get("papel") or ""
                    items.append(f"{name} ({role})" if role else name)
            return _finish(items)

    # Formato lista de dicts sem ser literal valido: {'name': '..','role': '..'}; {...}
    if "'name'" in raw and "{'" in raw:
        for name, role in DICT_RE.findall(raw):
            items.append(f"{name} ({role})" if role else name)
        if items:
            return _finish(items)

    # Texto livre: separa em ; e , no nivel 0
    for part in split_top_level(raw):
        part = clean_item(part)
        if part:
            items.append(part)
    return _finish(items)


GARBAGE_PATTERNS = [
    r"^publicado pela empresa$",
    r"^vou me$",
    r"^de sua empresa$",
    r"^privacidadeda gazeta$",
    r"^getty images clique$",
    r"^getty images$",
    r"^copyright folha$",
    r"^folha recurso$",
    r"^jair bolsonaro recurso$",
    r"^technology agency$",
    r"^zona leste$",
    r"^receita federal$",
    r"^carbono oculto$",
    r"^corpo especial$",
    r"^segundo durigan$",
    r"^dario durigan$",
    r"^avenida vasco$",
    r"^engenho velho$",
    r"^lemos brito$",
    r"^seguro social$",
    r"^instituto nacional$",
    r"^supremo tribunal federal$",
    r"^relacionados governo$",
    r"^congresso nacional$",
    r"^assembleias legislativas$",
    r"^secretaria estadual$",
    r"^diretoria regional noroeste$",
    r"^santa catarinarealizou$",
    r"^sem fronteiras$",
    r"^arthur pacheco$",
    r"^reino unido$",
    r"^acompanharam lagroiva$",
    r"^cunha portal$",
    r"^sem desconto$",
    r"^wolney queiroz$",
    r"^mundo outro canal$",
    r"^virgem libra$",
    r"^brigitte macron$",
    r"^rosana hermann$",
    r"^criminal federal$",
    r"^atividades financeiras$",
    r"^mundo outro canal$",
    r"^virgem libra$",
    r"^brigitte macron$",
    r"^rosana hermann$",
    r"^criminal federal$",
    r"^atividades financeiras$",
    r"^santa catarina$",
    r"^minas gerais$",
    r"^technology agency$",
    r"^diretoria regional$",
    r"^coluna esplanada$",
    r"^serasa experian$",
    r"^tribunal federal$",
    r"^jocelaine santos leandro$",
    r"^telegram lembre$",
    r"^superior eleitoral$",
    r"^antonio carlos ferreira$",
    r"^centro estadual$",
    r"^assembleia legislativa$",
    r"^azevedo marques$",
    r"^andrei augusto passos$",
    r"^roberto maia$",
    r"^tribunal regional eleitoral$",
    r"^carlos camargo ribas$",
    r"^carlos lupi$",
    r"^pedro pitombo$",
    r"^adriano lima$",
    r"^marcinho oliveira$",
    r"^luiz fux$",
    r"^cristiano zanin$",
    r"^senado moraes$",
    r"^glauber braga$",
    r"^conselho nacional$",
    r"^lula marques$",
    r"^senado moraes$",
    r"^privacidadeda gazeta$",
    r"^pieremilio sammarco$",
    r"^segundo fabio pagnozzi$",
    r"^mariana braga$",
    r"^valdemar costa neto$",
    r"^eduardo bolsonaro$",
]


def is_garbage(item: str) -> bool:
    """Verifica se um item e lixo conhecido (artefatos de extracao)."""
    normalized = item.lower().strip()
    for pattern in GARBAGE_PATTERNS:
        if re.match(pattern, normalized):
            return True
    return False


def _finish(items: list[str]) -> list[str]:
    seen, out = set(), []
    for it in items:
        it = clean_item(it)
        if not it or it in seen or is_garbage(it):
            continue
        seen.add(it)
        out.append(it)
    return out


def load_existing_anot() -> dict:
    """Carrega as anotações existentes se existirem."""
    if ANOT_OUT.exists():
        return json.loads(ANOT_OUT.read_text(encoding="utf-8"))
    return {"docs": {}, "atributos": {}}


def save_anot(anot: dict):
    """Salva as anotações em arquivo."""
    ANOT_OUT.write_text(json.dumps(anot, ensure_ascii=False, indent=1), encoding="utf-8")


# =============================================================================
# AVISO CRÍTICO - NUNCA APAGAR ANOTAÇÕES MANUAIS SEM AUTORIZAÇÃO
# =============================================================================
# As anotações salvas em anotacoes.json são feitas manualmente pelo usuário
# através da interface de validação. Elas representam trabalho humano de correção
# das extrações do modelo LLM.
#
# NUNCA remova, limpe ou sobrescreva as chaves "docs" (anotações por documento)
# ou "atributos" de anotacoes.json sem autorização explícita do usuário.
#
# Se precisar regenerar base_processada.json, PRESERVE as anotações existentes.
# O app.py já sanitiza automaticamente índices inválidos ao carregar cada doc.
# =============================================================================

def main() -> int:
    # Try clean CSV first (no extracted entities)
    if CLEAN_CSV.exists():
        print(f"Usando CSV limpo: {CLEAN_CSV}")
        df = pd.read_csv(CLEAN_CSV)
    elif RAW_CSV.exists():
        print(f"Usando CSV original (extrações presentes): {RAW_CSV}")
        df = pd.read_csv(RAW_CSV)
        df = df.drop(columns=[c for c in df.columns if c.startswith("Unnamed")])
    else:
        print(f"CSV nao encontrado: nem {CLEAN_CSV} nem {RAW_CSV}", file=sys.stderr)
        return 1

    docs = []
    for i, row in df.iterrows():
        url = row.get("url")
        
        # Check if this row has extracted entities (original CSV) or not (clean CSV)
        has_original_data = all([
            str(row.get("empresa(s)", "")).strip(),
            str(row.get("pessoa(s)", "")).strip(),
            str(row.get("fraude", "")).strip()
        ])
        
        if has_original_data:
            # Extract entities from original CSV
            docs.append({
                "id": int(i),
                "title": str(row.get("title") or "").strip(),
                "url": "" if pd.isna(url) else str(url).strip(),
                "date": "" if pd.isna(row.get("date_publication")) else str(row.get("date_publication")),
                "text": str(row.get("text") or ""),
                "empresas": parse_entidades(row.get("empresa(s)")),
                "pessoas": parse_entidades(row.get("pessoa(s)"), com_papel=True),
                "fraudes": parse_entidades(row.get("fraude")),
                "has_original_data": True
            })
        else:
            # Clean CSV - empty entities, only metadata
            docs.append({
                "id": int(i),
                "title": str(row.get("title") or "").strip(),
                "url": "" if pd.isna(url) else str(url).strip(),
                "date": "" if pd.isna(row.get("date_publication")) else str(row.get("date_publication")),
                "text": str(row.get("text") or ""),
                "empresas": [],
                "pessoas": [],
                "fraudes": [],
                "has_original_data": False
            })

    OUT.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    print(f"{len(docs)} documentos -> {OUT}")
    for k in ("empresas", "pessoas", "fraudes"):
        tot = sum(len(d[k]) for d in docs)
        vazio = sum(1 for d in docs if not d[k])
        print(f"  {k:9s}: {tot:5d} itens | {vazio} docs sem itens")
    
    # Preserva anotações existentes (não limpa).
    # O app.py sanitiza automaticamente os índices inválidos ao carregar cada doc.
    existing_anot = load_existing_anot()
    
    # Garante que a estrutura tem as chaves necessárias
    if "docs" not in existing_anot:
        existing_anot["docs"] = {}
    if "atributos" not in existing_anot:
        existing_anot["atributos"] = {}
    
    save_anot(existing_anot)
    print(f"Anotações preservadas: {len(existing_anot.get('docs', {}))} docs, {len(existing_anot.get('atributos', {}))} atributos")
    print(f"Anotações salvas em: {ANOT_OUT}")
    
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
