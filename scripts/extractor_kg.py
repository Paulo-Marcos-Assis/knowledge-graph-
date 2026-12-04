#!/usr/bin/env python3
"""Extrator KG — ported from KG repo for this ontologia unificada (fr:).

Etapa 2 do pipeline Text-to-KG: recebe o texto COMPLETO de uma notícia e gera
triplas RDF (Turtle) ancoradas na ontologia `fr:`. Saída validada com rdflib
em coletate: resposta inválida não é aceita silenciosamente.

Uso:
    python3 extractor_kg.py --split Datasets/splits/split_val.json --model qwen3.8:27b --timeout 420 --limit 7 --out kg_outputs/val_qwen38.json
    python3 extractor_kg.py --self-test     # valida os few-shots e a ontologia
"""
import argparse
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

from rdflib import Graph, URIRef, Literal, Namespace
from rdflib.namespace import RDF, XSD

BASE_DIR = Path(__file__).resolve().parent.parent
ONTOLOGIA = BASE_DIR / "ontologia" / "fr_unificada.ttl"
FEWSHOT = BASE_DIR / "Datasets" / "few_shot_final.json"

FR = Namespace("http://example.org/ceos/fraude#")
EX = Namespace("http://example.org/ceos/")

PREFIXES = """@prefix fr: <http://example.org/ceos/fraude#> .
@prefix ex: <http://example.org/ceos/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""

# Ontology parts — derivado de ontologia/fr_unificada.ttl (estão aqui apenas
# para transmitir a ontologia no prompt, não para ser fonte canônica).
ONTOLOGY_PARTS = {
    "Classes": ["Pessoa", "Empresa", "OrgaoPublico", "Localidade", "Municipio",
                "Licitacao", "Fraude", "Noticia", "Role", "Portal",
                "ModalidadeLicitacao", "TipoFraude", "StatusProcessual"],
    "ObjectProps": ["menciona", "relataFraude", "tipoFraude", "envolvePessoa",
                    "envolveEmpresa", "envolveOrgao", "relativaALicitacao", "ocorreEm",
                    "realizadaPor", "possuiModalidade", "publicadaEm", "atuouComo",
                    "relacionadaCom", "socioDe", "statusPessoa", "investigadoPor",
                    "escritaPor"],
    "DatatypeProps": ["mencaoOriginal", "nomeNormalizado", "cnpj", "cargo",
                      "periodoInicio", "periodoFim", "tipoRelacao", "valorReais",
                      "anoLicitacao", "numeroEdital", "trechoOrigem", "temURL",
                      "temTitulo", "temDataPublicacao"],
    "TipoFraude": ["fr:FraudeLicitacao", "fr:DirecionamentoLicitacao",
                   "fr:Superfaturamento", "fr:CartelConluio", "fr:DocumentoFalso",
                   "fr:Corrupcao", "fr:Peculato", "fr:LavagemDinheiro",
                   "fr:DesvioRecursosPublicos", "fr:FalsidadeIdeologica",
                   "fr:FraudeContratual", "fr:FraudeBancaria", "fr:OutroTipo"],
    "StatusProcessual": ["fr:Investigado", "fr:Denunciado", "fr:Condenado",
                         "fr:Absolvido", "fr:StatusNaoInformado"],
    "ModalidadeLicitacao": ["fr:PregaoEletronico", "fr:PregaoPresencial",
                            "fr:Concorrencia", "fr:DispensaLicitacao",
                            "fr:InexigibilidadeLicitacao"],
}

# Predicados da ontologia que NÃO entram no prompt (escopo: só envolvidos na fraude)
PROMPT_OBJECT_PROPS = [p for p in ONTOLOGY_PARTS["ObjectProps"]
                       if p not in ("escritaPor", "investigadoPor")]

DIRECTIONS = f"""You will receive a Brazilian news article about fraud.
Your task is to create RDF triples in Turtle that describe the entities and relations in the article, using ONLY the classes and properties below.

Scope — extract ONLY entities ACTIVELY INVOLVED in the fraud event:

KEEP (núcleo):
- People who perpetrated, participated in, benefited from, or were complicit/omissive in the fraud
  (e.g., "o prefeito foi preso", "o secretário estava junto com o dono da empresa tal").
- Their socio/family link when part of the scheme (e.g., "irmão do prefeito", "sócio do diretor",
  "laranja", "operador").
- Companies of the scheme (bid winner, contractor, front company); public organs used as instrument
  or victim of the fraud (e.g., the city hall that bid, the executing secretariat, SAMAE-like autarquias).
- The licitação/contract object; the fraud event; its location; the role/cargo of the involved people;
  the news article itself (Noticia) and the Portal that published it (provenance only).
- Status processual of the involved people, only as stated in the article.

DROP (periferia — do NOT create nodes or edges for):
- Anyone who only denounces, investigates, prosecutes, judges or publishes the fraud:
  vereador denunciante, delegado, polícia, DEIC, GAECO, Ministério Público/promotor, juiz, tribunais,
  TCE/TCU/CGU/Receita (when merely auditing), CPI, câmaras legislativas, advogados, testemunhas,
  peritos, jornalistas.
- If a peripheral actor is quoted, their speech may stay ONLY inside fr:trechoOrigem — never as a
  Pessoa/OrgaoPublico node or as any edge.

Police/institutional OPERATION names (e.g., "Operação Carbono Oculto", "Operação Câmbio Fantasma"), when present, may ONLY appear inside fr:trechoOrigem of the Fraude — never as the Fraude's identity, never as fr:mencaoOriginal or fr:nomeNormalizado of the Fraude, and never as a separate node.
fr:mencaoOriginal of the Fraude MUST be a literal phrase from the article that names or describes the fraud event itself (e.g., "golpe do dólar", "golpe de R$ 408 mil") — never the operation name and never an invented label.

Content language: the articles are written in Brazilian Portuguese (pt-BR).
The article's title is provided below (Title: ...). You may quote the title verbatim as fr:mencaoOriginal of the Fraude ONLY if it names/describes the fraud event;
otherwise use a literal phrase from the article body. Every fr:mencaoOriginal must be literal text — copy it exactly from the source.
fr:mencaoOriginal is ALWAYS copied verbatim from the article — never translated,
never paraphrased. fr:nomeNormalizado = the same name converted to ASCII, UPPERCASED,
with ONLY characters [A-Z0-9_] (no accents, spaces, hyphens, punctuation or lowercase).
Preserve legitimate acronyms (CASAN, SAMAE_BRUSQUE); derive it from fr:mencaoOriginal,
not from a cargo/role label.

Classes: {", ".join(ONTOLOGY_PARTS["Classes"])}
Object properties: {", ".join(PROMPT_OBJECT_PROPS)}
Datatype properties: {", ".join(ONTOLOGY_PARTS["DatatypeProps"])}
Fraud types (choose exactly ONE of these per fr:Fraude; prefer the MOST SPECIFIC type;
use fr:OutroTipo only when no other type fits honestly):
  {", ".join(ONTOLOGY_PARTS["TipoFraude"])}
Procedural status — MANDATORY for EVERY fr:Pessoa: emit exactly one fr:statusPessoa.
If the article states it, use the literal evidence: "condenado"/"condenação" ⇒ fr:Condenado;
"denunciado"/"denúncia" ⇒ fr:Denunciado; "investigado"/"investigação" ⇒ fr:Investigado.
If the article does not state any status, emit fr:StatusNaoInformado explicitly.
Never invent a status the article does not state:
  {", ".join(ONTOLOGY_PARTS["StatusProcessual"])}
Bid modalities (only if explicit, else omit):
  {", ".join(ONTOLOGY_PARTS["ModalidadeLicitacao"])}

Rules:
- IRIs: ex:<Class>_<NormalizedName> (ASCII, underscore), e.g. ex:Fraude_Fraude_em_Licitacao_SP_2024.
- fr:mencaoOriginal = exact text from the article; fr:nomeNormalizado = SAME NAME in ASCII, UPPERCASED, [A-Z0-9_] only (no accents/spaces/hyphens; acronyms preserved).
- fr:trechoOrigem = the sentence in the article that supports each fr:Fraude (required, exactly one per Fraude).
- fr:cargo = the role as the article describes it (e.g. "ex-prefeito de Botuverá"); fr:atuouComo links the Pessoa to a Role node.
- Do NOT invent facts that the article does not state (CNPJ, values, dates, municipalities, crimes).
- Do NOT emit operations/programs/generic terms as empresas or fraudes.
- Companies: PRIVATE, PUBLIC or MIXED-ECONOMY companies are all valid fr:Empresa when they are part of the fraud scheme (contractor, bidder, front, victim — e.g. Casan/Celesc). Public organs (city hall, secretariat, autarquia, TCE/TCU/CGU, MP, police, courts) are fr:OrgaoPublico only when they are instrument/victim/counterparty of the fraud (licitação, desvio, contrato); when they merely investigate, prosecute, judge or audit, DROP them (periferia).
- Peripheral institutional actors (Scope above) are never extracted, even if extensively quoted.
- Municipalities are never Empresa.
- Each fr:Fraude MUST have at least one fr:envolvePessoa and one fr:envolveEmpresa whenever the article names or describes an involved person/company. If the name is absent but the article describes the participant (e.g. "dono do imóvel"), create a descriptive fr:Pessoa/fr:Empresa node instead of omitting the slot.
- Order = order of appearance in the article; never duplicates.
- Output ONLY Turtle — no explanations, no markdown fences, no text before or after.

I will show you TWO examples. Complete the third one by same pattern.
"""


def load_fewshots():
    return json.loads(FEWSHOT.read_text(encoding="utf-8"))


def norm_iri(name: str) -> str:
    """Cria um fragment IRI limpo a partir de um nome/label."""
    s = unicodedata.normalize("NFD", str(name))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return s or "NAO_ESPECIFICADO"


def normalize_date(s) -> str | None:
    """Normaliza datas do split para xsd:date (YYYY-MM-DD).
    Aceita: YYYY-MM-DD, ISO datetimes (2021-01-19T10:18:37-03:00) e DD/MM/YYYY."""
    s = str(s or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$", s)
    if m:
        return m.group(0)[:10]
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", s)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.match(r"^(\d{4})/(\d{2})/(\d{2})$", s)
    if m:
        return m.group(0).replace("/", "-")
    return None


def inject_provenance(g: Graph, doc: dict) -> int:
    """Injeta no nó fr:Noticia do grafo os metadados de proveniência vindos do split
    (url, título, data) — determinístico, substitui valores existentes (inclusive
    valores fabricados pelo modelo, ex.: URL 'exemplo.com')."""
    noticia = next(g.subjects(RDF.type, FR.Noticia), None)
    if noticia is None:
        return 0
    for p in (FR.temURL, FR.temTitulo, FR.temDataPublicacao):
        g.remove((noticia, p, None))
    added = 0
    url = str(doc.get("url") or "").strip()
    if url:
        g.add((noticia, FR.temURL, Literal(url, datatype=XSD.anyURI)))
        added += 1
    title = str(doc.get("title") or "").strip()
    if title:
        g.add((noticia, FR.temTitulo, Literal(title)))
        added += 1
    d = normalize_date(doc.get("date"))
    if d:
        g.add((noticia, FR.temDataPublicacao, Literal(d, datatype=XSD.date)))
        added += 1
    return added


def build_example_turtle(case: dict) -> str:
    """Converte o few-shot (formato entidades+relacoes) para Turtle."""
    entidades = case["expected"]["entidades"]
    relacoes = case["expected"]["relacoes"]
    g = Graph()
    g.bind("fr", FR)
    g.bind("ex", EX)
    g.bind("xsd", XSD)

    def node(iri_str):
        return URIRef(f"http://example.org/ceos/{iri_str.split(':')[-1]}")

    class_map = {k: k for k in entidades}
    for cls_key, items in entidades.items():
        cls = cls_key
        for ent in items:
            if not isinstance(ent, dict):
                continue
            iri = ent.get("id") or f"ex:{cls}_{norm_iri(ent.get('nomeNormalizado') or ent.get('mencaoOriginal') or 'X')}"
            s = node(iri)
            g.add((s, RDF.type, FR[cls]))
            for k, v in ent.items():
                if k == "id":
                    continue
                if v in ("", None):
                    continue
                pred = {
                    "trechoOrigem": FR.trechoOrigem,
                    "mencaoOriginal": FR.mencaoOriginal,
                    "nomeNormalizado": FR.nomeNormalizado,
                    "cargo": FR.cargo,
                    "periodoInicio": FR.periodoInicio,
                    "periodoFim": FR.periodoFim,
                    "tipoRelacao": FR.tipoRelacao,
                    "valorReais": FR.valorReais,
                    "anoLicitacao": FR.anoLicitacao,
                    "numeroEdital": FR.numeroEdital,
                    "cnpj": FR.cnpj,
                    "tipoFraude": FR.tipoFraude,
                    "temURL": FR.temURL,
                    "temTitulo": FR.temTitulo,
                    "temDataPublicacao": FR.temDataPublicacao,
                    "statusPessoa": FR.statusPessoa,
                    "relataFraude": FR.relataFraude,
                }.get(k)
                if pred is None:
                    continue
                if pred in (FR.tipoFraude, FR.statusPessoa):
                    g.add((s, pred, node(v)))
                elif pred == FR.anoLicitacao:
                    g.add((s, pred, Literal(str(v), datatype=XSD.gYear)))
                elif pred == FR.periodoInicio or pred == FR.periodoFim:
                    try:
                        g.add((s, pred, Literal(str(int(v)), datatype=XSD.gYear)))
                    except Exception:
                        pass
                elif pred == FR.valorReais:
                    try:
                        g.add((s, pred, Literal(str(v), datatype=XSD.decimal)))
                    except Exception:
                        g.add((s, pred, Literal(str(v))))
                elif pred == FR.temDataPublicacao:
                    g.add((s, pred, Literal(str(v), datatype=XSD.date)))
                else:
                    g.add((s, pred, Literal(str(v))))

    for rel in relacoes:
        if not isinstance(rel, dict) or "s" not in rel or "p" not in rel or "o" not in rel:
            continue
        s, p, o = node(rel["s"]), node(rel["p"]), rel["o"]
        if isinstance(o, str) and (o.startswith("ex:") or o.startswith("fr:")):
            o = node(o)
        else:
            o = Literal(str(o))
        g.add((s, p, o))
        if rel.get("tipoRelacao"):
            g.add((s, FR.tipoRelacao, Literal(str(rel["tipoRelacao"]))))

    return g.serialize(format="turtle")


def build_prompt(article: str, title: str | None = None) -> str:
    examples = []
    for case in load_fewshots():
        examples.append(f"Title: {case.get('title', '')}\nArticle: {case['text']}\nTurtle:\n{build_example_turtle(case)}\n")
    title_line = f"Title: {title}\n" if title else ""
    return DIRECTIONS + "\n".join(examples) + f"\n{title_line}Article: {article}\nTurtle:\n"


def _all_fr_vocab_names():
    names = set(ONTOLOGY_PARTS["Classes"])
    names |= set(ONTOLOGY_PARTS["ObjectProps"])
    names |= set(ONTOLOGY_PARTS["DatatypeProps"])
    for k in ("TipoFraude", "StatusProcessual", "ModalidadeLicitacao"):
        names |= {v.replace("fr:", "") for v in ONTOLOGY_PARTS[k]}
    return names

_FR_NAMES = _all_fr_vocab_names()


def normalize_prefixes(raw: str) -> str:
    """Modelo frequentemente escreve ex:menciona/ex:DesvioRecursosPublicos
    (prefixo de instância no lugar de propriedade/individual da ontologia).
    Troca apenas nomes que pertencem ao vocabulário fr: (classes/props/indivíduos)."""
    def repl(match):
        name = match.group(1)
        if name in _FR_NAMES:
            return f"fr:{name}"
        return match.group(0)
    return re.sub(r"ex:([A-Za-z0-9_]+)", repl, raw)


def clean_turtle(raw: str) -> str:
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
    raw = re.sub(r"```(?:turtle|ttl)?", "", raw)
    lines = [l for l in raw.splitlines() if not l.lower().startswith(("here are", "sure, here"))]
    return "\n".join(lines).strip()


def parse_turtle(raw: str) -> Graph:
    g = Graph()
    g.parse(data=PREFIXES + normalize_prefixes(clean_turtle(raw)), format="turtle")
    return g


def extract(article: str, model: str, base_url: str, timeout: int = 420, think: bool = False, title: str | None = None):
    import urllib.request
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": build_prompt(article, title)}],
        "stream": False,
        "think": think,
        "options": {"temperature": 0},
    }).encode()
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/chat",
        data=body, headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    latency = time.time() - t0
    raw = data.get("message", {}).get("content", "")
    return raw, latency


def classify_error(error: str) -> str:
    """Classe curta do erro para o relatório de parada automática."""
    s = str(error or "").lower()
    if "timed out" in s or "timeout" in s:
        return "timeout"
    if "http error" in s:
        return "http"
    if "connection refused" in s or "connection" in s or "closed connection" in s:
        return "conexão"
    return "turtle/parsing/outro"


def benchmark_one(article: str, model: str, base_url: str, doc: dict | None = None,
                  timeout: int = 420):
    """Extrai 1 vez: devolve dict com turtle, latência e status.
    Se `doc` (com url/title/date do split) for passado, injeta a proveniência determinística."""
    title = (doc or {}).get("title") if doc else None
    try:
        raw, latency = extract(article, model, base_url, timeout=timeout, title=title)
        try:
            g = parse_turtle(raw)
            inj = inject_provenance(g, doc) if doc else 0
            return {"model": model, "ttl_ok": True, "triples": len(g),
                    "latency": latency, "turtle": g.serialize(format="turtle"), "provenance_injected": inj}
        except Exception as e:
            return {"model": model, "ttl_ok": False, "triples": 0,
                    "latency": latency, "error": str(e)[:200]}
    except Exception as e:
        return {"model": model, "ttl_ok": False, "triples": 0,
                "latency": 0.0, "error": str(e)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", help="split JSON (limite com --limit)")
    ap.add_argument("--model", default="qwen3.8:27b")
    ap.add_argument("--base-url", default="https://ollama.ceos.ufsc.br")
    ap.add_argument("--limit", type=int, default=0, help="0 = todos os docs do split")
    ap.add_argument("--out", help="arquivo de saída (JSON)")
    ap.add_argument("--timeout", type=int, default=420,
                    help="timeout por requisição em segundos (default 420 = 7 min)")
    ap.add_argument("--max-consecutive-failures", type=int, default=3,
                    help="parar após N falhas consecutivas de qualquer tipo (default 3)")
    ap.add_argument("--self-test", action="store_true", help="valida a ontologia, os few-shots e o prompt")
    ap.add_argument("--fresh", action="store_true", help="ignora saída existente e refaz tudo")
    args = ap.parse_args()

    if args.self_test:
        g = Graph().parse(str(ONTOLOGIA), format="turtle")
        print(f"ontologia: {len(g)} triplas")
        for case in load_fewshots():
            t = build_example_turtle(case)
            Graph().parse(data=PREFIXES + t, format="turtle")
            print(f"few-shot OK: {case.get('title', case.get('url', '?'))}")
        return

    if not args.split:
        raise SystemExit("use --split ou --self-test")

    docs = json.loads(Path(args.split).read_text(encoding="utf-8"))
    if args.limit:
        docs = docs[: args.limit]

    # --- Registro de exclusões (não é fraude empresarial) ---
    sys.path.insert(0, str(BASE_DIR / "validacao"))
    try:
        import excluidos
        ex_urls = excluidos.excluded_urls()
        before = len(docs)
        docs = [d for d in docs if d.get("url") not in ex_urls]
        if len(docs) != before:
            print(f"[excluidos_fraude.json] ignorando {before - len(docs)} doc(s) fora do escopo (não reprocessar)")
    except Exception as e:
        print(f"aviso: registro de exclusões indisponível ({e}); prosseguindo sem filtro")

    # --- resume: carrega o que já existe em --out e pula URLs já extraídos com sucesso ---
    prior = {}
    out_path = Path(args.out) if args.out else None
    if out_path and out_path.exists() and not args.fresh:
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            prior = {r.get("url"): r for r in prev if isinstance(r, dict) and r.get("url")}
        except Exception:
            print(f"aviso: não foi possível ler {out_path} para resume — começando do zero.")
    reused = sum(1 for d in docs if d["url"] in prior and prior[d["url"]].get("ttl_ok"))
    if reused:
        print(f"resume: {reused} docs já extraídos com sucesso — serão reaproveitados (use --fresh para refazer)")

    out = []
    consecutive_failures = 0
    last_error = ""
    for i, doc in enumerate(docs):
        url = doc["url"]
        p = prior.get(url)
        if p is not None and p.get("ttl_ok") and not args.fresh:
            print(f"[{i+1}/{len(docs)}] SKIP (resume): {url[:60]} -> ttl_ok=True (já existe)")
            out.append(p)
            # Um sucesso já validado também zera a sequência: sem isso, falhas
            # antigas separadas por sucessos reaproveitados causariam parada
            # prematura no resume.
            consecutive_failures = 0
            last_error = ""
            if out_path:
                out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
            continue
        res = benchmark_one(doc["text"], args.model, args.base_url, doc, timeout=args.timeout)
        res["url"] = doc["url"]
        res["title"] = doc["title"]
        if res.get("ttl_ok"):
            consecutive_failures = 0
            last_error = ""
        else:
            consecutive_failures += 1
            last_error = res.get("error", "erro não informado")
        print(f"[{i+1}/{len(docs)}] {doc['url'][:60]} -> ttl_ok={res['ttl_ok']} "
              f"triples={res['triples']} ({res['latency']:.1f}s) "
              f"falhas_consec={consecutive_failures}")
        out.append(res)
        if out_path:
            out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        if consecutive_failures >= args.max_consecutive_failures:
            reason = (
                f"PARADA AUTOMÁTICA: {consecutive_failures} falhas consecutivas de qualquer tipo "
                f"({classify_error(last_error)}).\n"
                f"Última URL: {url}\n"
                f"Último erro: {last_error}\n"
                f"Entradas salvas em {out_path or '<sem --out>'}: {len(out)} "
                f"({sum(1 for r in out if r['ttl_ok'])} ok). "
                "Nenhuma extração adicional foi tentada."
            )
            print("\n" + reason)
            raise SystemExit(reason)
    if out_path:
        ok = sum(1 for r in out if r["ttl_ok"])
        print(f"\nSalvo em {out_path} | {ok}/{len(out)} ttl_ok")


if __name__ == "__main__":
    main()
