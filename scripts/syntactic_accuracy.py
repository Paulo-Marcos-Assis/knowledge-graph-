#!/usr/bin/env python3
"""Syntactic accuracy (referência 'Quality Assessment', cap. livro.txt) — versão simples.

Definição seguida (NÃO inventada): "a ratio between the number of invalid values
of a given property and the total number of values for the same property".
    syntactic_accuracy(property) = 1 - invalid_values / total_values
    overall = 1 - total_invalid / total_total

O que conta como "valor inválido" (somente regras JÁ declaradas pela ontologia
+ formas óbvias; NÃO inventa regra nova):
  - valor incompatível com o range declarado / datatype errado / literal malformado;
  - controled vocabulary fora da lista (fr:tipoFraude, fr:statusPessoa, etc.);
  - fr:nomeNormalizado não no formato MAIÚSCULAS/sem acentos/sublinhados;
  - fr:temDataPublicacao que não é data ISO;
  - fr:temURL que não é URI;
  - string vazia em campo de texto obrigatório de forma.
NÃO conta "faltante" (missing) como inválido — faltante é *completeness* (outra
dimensão da referência). Sem valores no total => accuracy não calculada (null).

NÃO calcula semantic accuracy (é humano/gold + precisão; ver metricas_kg.py).
NÃO inventa número.

Uso:
  python3 validacao/syntactic_accuracy.py --turtle validacao/grafo_ouro.ttl
  python3 validacao/syntactic_accuracy.py --turtle arquivo.ttl --shacl
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from rdflib import Graph, URIRef, Literal, Namespace, RDF

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
ONTOLOGIA = ROOT / "ontologia" / "fr_unificada.ttl"
SHAPES = ROOT / "ontologia" / "shapes.ttl"

FR = Namespace("http://example.org/ceos/fraude#")
XSD_DATE = URIRef("http://www.w3.org/2001/XMLSchema#date")
XSD_ANYURI = URIRef("http://www.w3.org/2001/XMLSchema#anyURI")
XSD_STRING = URIRef("http://www.w3.org/2001/XMLSchema#string")

# formato canônico de nomeNormalizado (já regra do repo; não nova)
NORMALIZADO_RE = re.compile(r"^[A-Z0-9_]+$")
# data ISO 8601 simples AAAA-MM-DD (xsd:date)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(Z|[+-]\d{2}:\d{2})?$")
URI_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:[^\s]*$")

# propriedades de texto de forma onde "" = inválido (não 'faltante')
STRING_PROPS = {
    str(FR + "mencaoOriginal"), str(FR + "nomeNormalizado"),
    str(FR + "cargo"), str(FR + "trechoOrigem"), str(FR + "trechoOriginal"),
    str(FR + "titulo"), str(FR + "temTitulo"), str(FR + "temURL"),
}


def controlled_vocab(g: Graph, class_uri: URIRef):
    """Indivíduos fixos da T-Box para classes de vocabulário controlado."""
    return {str(s) for s in g.subjects(RDF.type, URIRef(str(class_uri)))}


def _datatype_ok(literal: Literal, expected_range):
    """datatype compatível com range declarado? literal malformado?"""
    if not isinstance(literal, Literal):
        return True  # objeto-URI: checado em range separado
    if literal.datatype is not None:
        if expected_range is not None and str(expected_range).startswith("http://www.w3.org/2001/XMLSchema#"):
            # range datatype declarado: exigir o mesmo datatype (ou string simples p/ xsd:string)
            if str(expected_range) == str(XSD_STRING) and literal.datatype in (None, XSD_STRING):
                pass
            elif str(literal.datatype) != str(expected_range):
                return False
        # valor malformado: tentar 'n3' / valor lexical
        try:
            literal.toPython()
        except Exception:
            return False
    else:
        # literal sem datatype onde range datatype XSD exige tipo
        if expected_range is not None and str(expected_range).startswith("http://www.w3.org/2001/XMLSchema#"):
            if str(expected_range) == str(XSD_STRING):
                return True
            # xsd:date/anyURI sem datatype explicito: testar forma lexical
            lex = str(literal)
            if str(expected_range) == str(XSD_DATE):
                return bool(DATE_RE.match(lex)) and _valid_date(lex[:10])
            if str(expected_range) == str(XSD_ANYURI):
                return bool(URI_RE.match(lex))
            return False
    return True


def _valid_date(s: str) -> bool:
    import datetime
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def analyze(ttl_text: str, ontologia_path=ONTOLOGIA, shacl=False, shapes_path=SHAPES):
    g = Graph()
    g.parse(data=ttl_text, format="turtle")
    ont = Graph()
    ont.parse(str(ontologia_path))

    # range declarado por propriedade (rdfs:range; union -> ignorado p/ checagem de datatype)
    range_of = {}
    for p, r in ont.subject_objects(URIRef("http://www.w3.org/2000/01/rdf-schema#range")):
        range_of.setdefault(str(p), set()).add(str(r))
    # datatype range só p/ XSD
    def datatype_range(p):
        rs = range_of.get(p, set())
        xsd = [r for r in rs if r.startswith("http://www.w3.org/2001/XMLSchema#")]
        return URIRef(xsd[0]) if xsd else None

    # vocabulários controlados
    controlled = {}
    for cls in ["TipoFraude", "StatusProcessual", "ModalidadeLicitacao"]:
        vals = controlled_vocab(ont, FR + cls)
        for p in ([FR + "tipoFraude"] if cls == "TipoFraude"
                  else [FR + "statusPessoa"] if cls == "StatusProcessual"
                  else [FR + "possuiModalidade"]):
            controlled.setdefault(str(p), set()).update(vals)

    total = defaultdict(int)
    invalid = defaultdict(int)
    invalid_examples = defaultdict(list)

    def mark(p, ok, obj, why):
        total[p] += 1
        if not ok:
            invalid[p] += 1
            if len(invalid_examples[p]) < 3:
                invalid_examples[p].append({"value": str(obj)[:120], "why": why})

    for s, p, o in g:
        ps = str(p)
        if ps == str(RDF.type):
            continue
        # 1) datatype / range
        ok = _datatype_ok(o, datatype_range(ps))
        why = "datatype incompativel com range ou literal malformado" if not ok else ""
        # 2) controled vocabulary
        if ps in controlled and isinstance(o, URIRef):
            if str(o) not in controlled[ps]:
                ok = False; why = "fora do vocabulario controlado"
        # 3) forma de nomeNormalizado
        if ps == str(FR + "nomeNormalizado"):
            if not isinstance(o, Literal) or not NORMALIZADO_RE.match(str(o)):
                ok = False; why = "nomeNormalizado fora do formato [A-Z0-9_]"
        # 4) data ISO
        if ps == str(FR + "temDataPublicacao"):
            lex = str(o)
            if not DATE_RE.match(lex) or not _valid_date(lex[:10]):
                ok = False; why = "temDataPublicacao nao e data ISO valida"
        # 5) URI
        if ps == str(FR + "temURL"):
            if not URI_RE.match(str(o)):
                ok = False; why = "temURL nao e URI"
        # 6) string vazia em campo de forma
        if ps in STRING_PROPS and isinstance(o, Literal) and str(o).strip() == "":
            ok = False; why = "valor de texto vazio"
        mark(ps, ok, o, why)

    per_property = {}
    T = sum(total.values()); I = sum(invalid.values())
    for p in sorted(total):
        t = total[p]; i = invalid[p]
        per_property[p.split("#")[-1]] = {
            "total": t, "invalid": i,
            "syntactic_accuracy": round(1 - i / t, 4) if t else None,
            "examples_invalid": invalid_examples.get(p, []),
        }

    out = {
        "definition": "syntactic_accuracy(property)=1-invalid_values/total_values; overall=1-total_invalid/total_total; invalid!=missing (missing=completeness); rules only from ontology + simple well-formedness; NOTHING invented; NOT semantic accuracy; NOT .",
        "rdflib_parseable": True,
        "total_triples": len(g),
        "overall": {"total_values": T, "invalid_values": I,
                    "syntactic_accuracy": round(1 - I / T, 4) if T else None},
        "per_property": per_property,
    }

    if shacl:
        try:
            import pyshacl
            conforms, rg, rtext = pyshacl.validate(
                ttl_text, shacl_graph=str(shapes_path), ont_graph=str(ontologia_path),
                inference="rdfs", data_graph_format="turtle", shacl_graph_format="turtle",
                ont_graph_format="turtle", advanced=True)
            SH = "http://www.w3.org/ns/shacl#"
            n = sum(1 for _ in rg.query(
                "SELECT ?v WHERE { ?v a <%sValidationResult> }" % SH))
            out["shacl"] = {"conforms": bool(conforms), "violations": n,
                            "note": "SHACL (formas completas incl. minCount/maxCount) reportado; nao fundido em syntactic_accuracy per-property; NOT conforms != NOT syntactic-accuracy-invalid."}
        except Exception as e:
            out["shacl"] = {"error": str(e)[:200]}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--turtle", required=True)
    ap.add_argument("--shacl", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = Path(args.turtle).read_text(encoding="utf-8")
    res = analyze(text, shacl=args.shacl)
    res["arquivo"] = args.turtle
    s = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(s, encoding="utf-8")
    print(s)


if __name__ == "__main__":
    main()
