"""Piloto: 5 notícias do IE_COMPANIES x qwen3.8:27b (CEOS).

Para cada notícia: extrai Turtle via files/prompt_extracao_kg.py, salva .ttl,
e compara com o rótulo do CSV (empresas/pessoas/tipo) -> tabelinha P/R/F1.

Uso: python3 avaliar_baseline.py [--model qwen3.8:27b] [--n 5] [--seed 42]
Saída: resultados_baseline/<id>.ttl + resultados_baseline/tabela.csv/.md
"""
import csv
import os
import re
import sys
import unicodedata
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent / "files"))
from prompt_extracao_kg import DEFAULT_BASE_URL, parse_turtle, build_prompt  # noqa: E402
import prompt_extracao_kg as P  # noqa: E402

CSV = "/home/paulo/CascadeProjects/IE_COMPANIES/DF_COMPANIES_CLEAN_II - DF_COMPANIES_CLEAN_II.csv"
OUT = Path(__file__).parent / "resultados_baseline"
MAX_CHARS = 4000  # trunca texto longo p/ piloto (registrado na tabela)

FRAUDE_MAP = [  # rótulo livre -> TipoFraude controlado (keywords)
    ("direcionamento", "fr:DirecionamentoLicitacao"),
    ("superfaturamento", "fr:Superfaturamento"),
    ("cartel", "fr:CartelConluio"),
    ("conluio", "fr:CartelConluio"),
    ("fals", "fr:DocumentoFalso"),  # falsificação, falsidade, documento falso
    ("corrup", "fr:Corrupcao"),
    ("licit", "fr:FraudeLicitacao"),
]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9 ]", "", s.upper()).strip()


def split_nomes(campo: str):
    """'Nome (papel), Outro (papel)' -> [(nome, papel)]. Sem papel -> (nome, '')."""
    if not str(campo).strip() or str(campo).lower() == "nan":
        return []
    parts = re.split(r"\),\s*", str(campo).strip())
    out = []
    for p in parts:
        p = p.rstrip(")").strip().rstrip(",").strip()
        m = re.match(r"^(.*?)\s*\((.*)$", p)
        if m:
            out.append((m.group(1).strip(), m.group(2).strip(") ")))
        elif p:
            out.append((p, ""))
    return out


def split_empresas(campo: str):
    if not str(campo).strip() or str(campo).lower() == "nan":
        return []
    return [e.strip() for e in str(campo).split(",") if e.strip()]


def map_fraude(rotulo: str):
    r = (rotulo or "").lower()
    return sorted({v for k, v in FRAUDE_MAP if k in r})


def prf(esperado: set, obtido: set):
    tp = len(esperado & obtido)
    p = tp / len(obtido) if obtido else (1.0 if not esperado else 0.0)
    r = tp / len(esperado) if esperado else 1.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return round(p, 2), round(r, 2), round(f, 2), tp


def lname(uri):
    s = str(uri)
    return s.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def extraidos(g):
    """Lê por nome local (tolerante a namespace inventado) e checa conformidade do namespace."""
    from rdflib.namespace import RDF
    emp, pes, tipos = set(), set(), set()
    ns_ok = False
    for s, p, o in g:
        for t in (s, p, o):
            if str(t).startswith("http://example.org/ceos"):
                ns_ok = True
    for s in set(g.subjects()):
        tipos_s = {lname(o) for o in g.objects(s, RDF.type)}
        nomes = {norm(str(o)) for p_, o in
                 [(p_, o) for p_ in g.predicates(s, None) for o in g.objects(s, p_)]
                 if lname(p_) in ("nomeNormalizado",)}
        if not nomes:
            nomes = {norm(str(o)) for p_ in g.predicates(s, None) for o in g.objects(s, p_)
                     if lname(p_) in ("mencaoOriginal",)}
        if "Empresa" in tipos_s:
            emp |= nomes
        if "Pessoa" in tipos_s:
            pes |= nomes
        if "Fraude" in tipos_s:
            for p_ in g.predicates(s, None):
                if lname(p_) == "tipoFraude":
                    for o in g.objects(s, p_):
                        tipos.add("fr:" + lname(o))
    return emp, pes, tipos, ns_ok


def main():
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "qwen3.8:27b"
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 5
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 42

    df = pd.read_csv(CSV)
    df = df[~df["text"].astype(str).str.lower().str.contains("botuver")].reset_index(drop=True)  # fora: few-shot
    df = df[df["text"].astype(str).str.len() >= 300].reset_index(drop=True)
    print(f"base: {len(df)} notícias (Botuverá excluído)", flush=True)

    rng = df.sample(frac=1, random_state=seed).reset_index(drop=True)
    sem_pessoa = rng[rng["pessoa(s)"].isna()]
    com_pessoa = rng[rng["pessoa(s)"].notna()]
    # 1 sem pessoas + resto com pessoas, priorizando tipos de fraude distintos
    escolhidas, vistos = [], set()
    if len(sem_pessoa):
        escolhidas.append(sem_pessoa.iloc[0])
    for _, row in com_pessoa.iterrows():
        chave = (map_fraude(row["fraude"]) or ["?"])[0]
        if chave not in vistos or len(escolhidas) >= n:
            escolhidas.append(row)
            vistos.add(chave)
        if len(escolhidas) >= n:
            break
    escolhidas = escolhidas[:n]

    OUT.mkdir(exist_ok=True)
    so_metricas = "--remetrics" in sys.argv  # reusa .ttl salvos, sem chamar o LLM
    from rdflib import Graph as RDFGraph
    linhas = []
    for i, row in enumerate(escolhidas):
        nid = f"n{i + 1}"
        texto = str(row["text"])[:MAX_CHARS]
        print(f"[{nid}] {str(row['title'])[:70]} (len={len(str(row['text']))}->{len(texto)})...", flush=True)
        try:
            if so_metricas:
                g = RDFGraph()
                g.parse(str(OUT / f"{nid}.ttl"), format="turtle")
                bruto = ""
            else:
                g, bruto = P.extract(texto, model=model, base_url=DEFAULT_BASE_URL)
            ok, erro = True, ""
            (OUT / f"{nid}.ttl").write_text(g.serialize(format="turtle"), encoding="utf-8")
        except Exception as e:  # Turtle inválido = falha (métrica)
            g, ok, erro = None, False, f"{type(e).__name__}"
            (OUT / f"{nid}.ERRO.txt").write_text(str(e)[:2000], encoding="utf-8")
        print(f"[{nid}] Turtle válido: {ok} {erro}", flush=True)

        esp_emp = {norm(e) for e in split_empresas(row["empresa(s)"])}
        esp_pes = {norm(nm) for nm, _ in split_nomes(row["pessoa(s)"])}
        esp_tip = set(map_fraude(row["fraude"]))
        if ok:
            obt_emp, obt_pes, obt_tip, ns_ok = extraidos(g)
        else:
            obt_emp, obt_pes, obt_tip, ns_ok = set(), set(), set(), False
        pe, re_, fe, tpe = prf(esp_emp, obt_emp)
        pp, rp, fp, tpp = prf(esp_pes, obt_pes)
        linhas.append({
            "id": nid, "titulo": str(row["title"])[:60], "turtle_ok": ok, "ns_ok": ns_ok,
            "n_esp_emp": len(esp_emp), "n_obt_emp": len(obt_emp),
            "P_emp": pe, "R_emp": re_, "F1_emp": fe,
            "n_esp_pes": len(esp_pes), "n_obt_pes": len(obt_pes),
            "P_pes": pp, "R_pes": rp, "F1_pes": fp,
            "tipos_esp": "|".join(sorted(esp_emp and esp_tip or esp_tip)),
            "tipos_obt": "|".join(sorted(obt_tip)),
            "url": row["url"],
        })

    pd.DataFrame(linhas).to_csv(OUT / "tabela.csv", index=False)
    with open(OUT / "tabela.md", "w", encoding="utf-8") as f:
        f.write(f"# Piloto {model} — {n} notícias (texto truncado em {MAX_CHARS} chars, Botuverá excluído)\n\n")
        f.write("| id | título | ttl ok | ns canônico? | emp P/R/F1 (esp→obt) | pes P/R/F1 (esp→obt) | tipos esp → obt |\n|---|---|---|---|---|---|---|\n")
        for L in linhas:
            f.write(f"| {L['id']} | {L['titulo']} | {'sim' if L['turtle_ok'] else 'NÃO'} | {'sim' if L['ns_ok'] else 'NÃO'} "
                    f"| {L['P_emp']}/{L['R_emp']}/{L['F1_emp']} ({L['n_esp_emp']}→{L['n_obt_emp']}) "
                    f"| {L['P_pes']}/{L['R_pes']}/{L['F1_pes']} ({L['n_esp_pes']}→{L['n_obt_pes']}) "
                    f"| {L['tipos_esp']} → {L['tipos_obt']} |\n")
    print("OK ->", OUT, flush=True)


main()
