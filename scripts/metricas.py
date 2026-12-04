#!/usr/bin/env python3
"""Calcula as metricas de validacao (precisao, recall, F1 etc.)."""
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
try:
    import excluidos
    EXCLUDE_URLS = excluidos.excluded_urls()
except Exception:
    EXCLUDE_URLS = set()
BASE_JSON = BASE / "base_processada.json"
ANOT_JSON = BASE / "anotacoes.json"

ATTRS = [
    ("empresas", "Empresa(s)"),
    ("pessoas", "Pessoa(s)"),
    ("cargo", "Cargo"),
    ("municipios", "Município(s)"),
    ("fraudes", "Fraude"),
]

def norm(s: str) -> str:
    """Normaliza para comparacao: minusculas, sem acentos, sem pontuacao/sufixos."""
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"\b(ltda|ltda\.?|s\.?a\.?|eireli|me|epp|sa|s\/a|cm|ltda eireli)\b", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def sim(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # token sort ratio manual
    ta, tb = " ".join(sorted(na.split())), " ".join(sorted(nb.split()))
    return max(
        SequenceMatcher(None, na, nb).ratio(),
        SequenceMatcher(None, ta, tb).ratio(),
    )


def load():
    docs = json.loads(BASE_JSON.read_text(encoding="utf-8"))
    anot = json.loads(ANOT_JSON.read_text(encoding="utf-8")) if ANOT_JSON.exists() else {}
    return docs, anot


def doc_pred_gold(doc: dict, anot_doc: dict | None = None):
    """Retorna (tp, fp, fn, detalhe) por atributo para um documento.

    - item extraido marcado 'correct'  -> TP
    - item extraido marcado 'incorrect' -> candidato a FP (pode virar TP se o
      usuario adicionou um item faltante quase identico = erro de grafia)
    - item adicionado pelo usuario     -> FN (se nao casar com nenhum extraido)
    """
    anot_doc = anot_doc or {}
    resultado = {}

    for attr, _ in ATTRS:
        extraidos = doc.get(attr, [])
        verdicts_all = anot_doc.get("verdicts") if isinstance(anot_doc.get("verdicts"), dict) else {}
        added_all = anot_doc.get("added") if isinstance(anot_doc.get("added"), dict) else {}
        verdicts = verdicts_all.get(attr) or {}
        if not isinstance(verdicts, dict):
            verdicts = {}
        adicionados = added_all.get(attr) or []
        if not isinstance(adicionados, list):
            adicionados = []

        tp = fp = 0
        incorretos_idx = []
        for idx, item in enumerate(extraidos):
            if attr == "cargo" and not str(item).strip():
                continue  # cargo vazio nao conta como item a validar
            v = verdicts.get(str(idx)) or verdicts.get(idx)
            if v == "correct":
                tp += 1
            elif v == "incorrect":
                incorretos_idx.append(idx)
            # None = nao julgado -> ignorado nesta rodada

        # Regra simples: extraido marcado ✗ = FP; item adicionado por voce = FN.
        # Nao ha conversao por similaridade de strings.
        fp_items = [extraidos[i] for i in incorretos_idx]
        fn_items = [str(add) for add in adicionados if str(add).strip()]
        fn = len(fn_items)
        fp = len(fp_items)
        resultado[attr] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "fp_items": fp_items,
            "fn_items": fn_items,
            "pendentes": sum(
                1 for i in range(len(extraidos))
                if not (attr == "cargo" and not str(extraidos[i]).strip())
                and (verdicts.get(str(i)) or verdicts.get(i)) not in ("correct", "incorrect")
            ),
        }
    return resultado


def compute_metrics(somente_concluidos: bool = True):
    docs, anot = load()
    anot_docs = anot.get("docs", {})

    por_attr = {a: {"tp": 0, "fp": 0, "fn": 0} for a, _ in ATTRS}
    docs_avaliados = 0
    docs_exatos = {a: 0 for a, _ in ATTRS}
    erros_fp = {a: [] for a, _ in ATTRS}
    erros_fn = {a: [] for a, _ in ATTRS}
    pendentes_total = 0

    excluidos_skipped = 0
    for doc in docs:
        if (doc.get("url") or "") in EXCLUDE_URLS:
            excluidos_skipped += 1
            continue
        a = anot_docs.get(str(doc["id"]))
        if not a:
            continue
        if somente_concluidos and not a.get("done"):
            continue
        docs_avaliados += 1
        res = doc_pred_gold(doc, a)
        for attr, _ in ATTRS:
            r = res[attr]
            por_attr[attr]["tp"] += r["tp"]
            por_attr[attr]["fp"] += r["fp"]
            por_attr[attr]["fn"] += r["fn"]
            pendentes_total += r["pendentes"]
            if r["fp"] == 0 and r["fn"] == 0 and r["pendentes"] == 0:
                docs_exatos[attr] += 1
            erros_fp[attr].extend(r["fp_items"])
            erros_fn[attr].extend(r["fn_items"])

    def prf(tp, fp, fn):
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f = 2 * p * r / (p + r) if (p + r) else 0.0
        jac = tp / (tp + fp + fn) if (tp + fp + fn) else 0.0
        return p, r, f, jac

    saida = {
        "docs_avaliados": docs_avaliados,
        "docs_totais": len(docs),
        "docs_excluidos": excluidos_skipped,
        "pendentes_itens": pendentes_total,
        "por_atributo": {},
        "micro": {},
        "macro": {},
    }
    P, R, F = [], [], []
    for attr, label in ATTRS:
        tp, fp, fn = por_attr[attr]["tp"], por_attr[attr]["fp"], por_attr[attr]["fn"]
        p, r, f, jac = prf(tp, fp, fn)
        acc_doc = docs_exatos[attr] / docs_avaliados if docs_avaliados else 0.0
        saida["por_atributo"][attr] = {
            "label": label,
            "tp": tp, "fp": fp, "fn": fn,
            "precisao": p, "recall": r, "f1": f,
            "acuracia_": jac,
            "acuracia_doc_exato": acc_doc,
            "fp_items": erros_fp[attr][:200],
            "fn_items": erros_fn[attr][:200],
        }
        P.append(p); R.append(r); F.append(f)

    TP = sum(por_attr[a]["tp"] for a, _ in ATTRS)
    FP = sum(por_attr[a]["fp"] for a, _ in ATTRS)
    FN = sum(por_attr[a]["fn"] for a, _ in ATTRS)
    p, r, f, jac = prf(TP, FP, FN)
    saida["micro"] = {"tp": TP, "fp": FP, "fn": FN, "precisao": p, "recall": r, "f1": f, "acuracia_": jac}
    saida["macro"] = {
        "precisao": sum(P) / len(P),
        "recall": sum(R) / len(R),
        "f1": sum(F) / len(F),
    }
    return saida


def progresso():
    docs, anot = load()
    anot_docs = anot.get("docs", {})
    concluidos = sum(1 for d in docs if (anot_docs.get(str(d["id"])) or {}).get("done"))
    return {
        "total": len(docs),
        "concluidos": concluidos,
        "em_andamento": sum(
            1 for d in docs
            if (anot_docs.get(str(d["id"])) or {}) and not (anot_docs.get(str(d["id"])) or {}).get("done")
        ),
    }


if __name__ == "__main__":
    m = compute_metrics()
    print(f"Docs avaliados: {m['docs_avaliados']}/{m['docs_totais']} (excluídos do escopo: {m.get('docs_excluidos', 0)})")
    for attr, label in ATTRS:
        a = m["por_atributo"][attr]
        print(f"{label:10s} P={a['precisao']:.3f} R={a['recall']:.3f} F1={a['f1']:.3f} (tp={a['tp']} fp={a['fp']} fn={a['fn']})")
    print(f"MICRO      P={m['micro']['precisao']:.3f} R={m['micro']['recall']:.3f} F1={m['micro']['f1']:.3f}")
    print(f"MACRO      F1={m['macro']['f1']:.3f}")
