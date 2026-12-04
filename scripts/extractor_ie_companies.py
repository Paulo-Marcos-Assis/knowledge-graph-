#!/usr/bin/env python3
"""Extrai pessoas, empresas e tipos de fraude de notícias (CSV de 4 colunas) via Ollama."""

import os
import json
import re
import csv
import sys
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional
import httpx
from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage

# ===========================
# MONKEY PATCH: desabilita SSL (Ollama com cert auto-assinado)
# ===========================
_original_client_init = httpx.Client.__init__

def _patched_client_init(self, *args, **kwargs):
    kwargs['verify'] = False
    return _original_client_init(self, *args, **kwargs)

httpx.Client.__init__ = _patched_client_init

# ===========================
# CONFIGURAÇÕES (env ou padrão)
# ===========================
BASE = Path(__file__).resolve().parent.parent  # raiz do repositório
INPUT_CSV = BASE / "DF_COMPANIES_CLEAN.csv"
OUTPUT_JSON = BASE / "validacao" / "extracoes_llm.json"
OUTPUT_CSV = BASE / "validacao" / "extracoes_llm.csv"
BASE_JSON = BASE / "validacao" / "base_processada.json"

OLLAMA_HOST = os.getenv('OLLAMA_HOST', 'https://ollama.ceos.ufsc.br')
SELECTED_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.8:27b")
LLM_TEMPERATURE = 0
LLM_TIMEOUT = 300  # segundos
EXTRACTOR_LIMIT = int(os.getenv("EXTRACTOR_LIMIT", "0"))  # 0 = processar tudo

# ===========================
# EXCEÇÕES
# ===========================
class LLMExtractionError(Exception):
    pass

# ===========================
# AUXILIARES
# ===========================
def _strip_accents(text: str) -> str:
    return ''.join(
        c for c in unicodedata.normalize('NFKD', text)
        if not unicodedata.combining(c)
    ).lower().strip()

def _clean_list(items: List) -> List[str]:
    out, seen = [], set()
    for it in items:
        s = str(it).strip().strip('"').strip("'").strip()
        if s and s not in seen:
            out.append(s)
            seen.add(s)
    return out

# ===========================
# CLASSE PRINCIPAL
# ===========================
class FeatureExtractor:
    def __init__(self):
        print(f"Extrator configurado: Ollama em {OLLAMA_HOST} | modelo: {SELECTED_MODEL}")
        self.llm = None
        self._llm_initialized = False

    def _ensure_llm(self):
        if not self._llm_initialized:
            print(f"Conectando ao Ollama em {OLLAMA_HOST} ...")
            try:
                self.llm = ChatOllama(
                    model=SELECTED_MODEL,
                    base_url=OLLAMA_HOST,
                    temperature=LLM_TEMPERATURE,
                    timeout=LLM_TIMEOUT,
                    streaming=False,
                    client_kwargs={"verify": False},
                    reasoning=False,
                )
                self._llm_initialized = True
                print("Conexão com Ollama estabelecida.")
            except Exception as e:
                print(f"ERRO ao conectar ao Ollama: {e}")
                self.llm = None
                self._llm_initialized = True

    def extract(self, text: str) -> Dict[str, List[str]]:
        default = {"pessoas": [], "cargo": [], "empresas": [], "municipios": [], "fraudes": []}
        self._ensure_llm()
        if not self.llm:
            raise LLMExtractionError("LLM/Ollama não inicializado")
        if not text or not isinstance(text, str):
            return default

        prompt = f"""
CONTEXTO:
Você é um especialista em extração de informações de notícias sobre fraudes em licitações públicas em Santa Catarina (SC), Brasil.

Extraia, de forma precisa e sem inferências, os atributos abaixo presentes EXPLICITAMENTE no texto da notícia:

1) pessoas: nomes de pessoas físicas mencionadas (prefeitos, secretários, empresários, investigadores, suspeitos, etc.).
2) cargo: cargo/função de cada pessoa mencionada, na MESMA ORDEM da lista "pessoas". Se o cargo não estiver explícito para alguma pessoa, use string vazia "" na posição correspondente para manter o alinhamento por índice. Se uma pessoa tiver MAIS DE UM cargo/função, junte todos em uma única string separada por "; " (ex.: "ministro ; desembargador convocado do TJDFT") na MESMA posição — não crie posições extras.
3) empresas: nomes de empresas privadas mencionados (NÃO órgãos públicos, prefeituras, secretarias, tribunais, ministérios públicos, siglas institucionais).
4) fraudes: tipos de fraude mencionados (fraude em licitação, direcionamento de licitação, simulação de licitação, superfaturamento, falsificação de documentos, corrupção, peculato, desvio de recursos públicos, lavagem de dinheiro, fraude a procedimentos licitatórios, etc.).
5) municipios: nomes de municípios/cidades mencionados (ex.: Rio do Sul, Itajaí, Blumenau, Florianópolis) — aparece apenas quando o texto cita o local de forma explícita.

REGRAS CRÍTICAS - NUNCA INVENTE NOMES (obrigatório):
- NUNCA invente, adapte, corrija ou complete nomes de pessoas. Extraia SOMENTE nomes que apareçam VERBATIM no texto.
- Se o nome não está escrito exatamente assim no texto, NÃO o extraia. Não adicione partículas ausentes (ex.: "dos", "da", "de"), não tire sobrenomes e não altere grafias.
- Exemplo proibido: se o texto diz "Alilton José Reis", NÃO extraia "Alilton José dos Reis". Se o texto não tem "dos", o nome correto no sistema é apenas "Alilton José Reis".
- Qualquer pessoa que não apareça exatamente como escrita no texto deve ser descartada. É preferível deixar de extrair um nome do que inventar um nome que não existe.

REGRA ESPECÍFICA PARA "empresas" (muito importante):
- O alvo é o NOME DE EMPRESAS PRIVADAS — empresas privadas, não instituições públicas.
- JAMAIS extraia órgãos e entidades públicas, mesmo que sejam partes ou investigados na notícia. Isso inclui: prefeituras e órgãos municipais, órgãos estaduais e federais, ministérios, secretarias, tribunais, juízos, delegacias, ministérios públicos, defensorias, controladorias, comissões parlamentares, etc.
- Exemplos que NÃO são empresas (nunca extraia): "MPSC (Ministério Público de Santa Catarina)", "Ministério Público", "Tribunal de Justiça", "TJSC", "Gaeco", "Polícia Civil", "Controladoria-Geral", "Prefeitura", "Secretaria de Saúde", "Câmara Municipal", "TCE", "Justiça Federal", "Ministério Público Federal", "Defensoria Pública", "Receita Federal", "Polícia Federal".
- Siglas institucionais (MPSC, TJSC, PC/SC, TCE etc.) também NÃO são empresas — são órgãos públicos.
- NÃO extraia nomes de municípios/cidades ("Rio do Sul, Lontras, Blumenau e Itajaí" em "municípios catarinenses de ..." são LOCAIS, não empresas), nem estados, países, bairros, comarcas.
- NÃO extraia nomes genéricos de obras, operações policiais (ex.: "Operação Verus Dominus"), programas ou projetos como se fossem empresas.
- NÃO extraia termos genéricos/vagos que não são um nome próprio de empresa, como "laranjas", "empresas laranjas", "empresa X", "as empresas", "fornecedor" — apenas o nome próprio (ex.: "Versa Engenharia") conta como extração.
- Em caso de dúvida se a entidade é uma empresa PRIVADA, prefira NÃO extrair e deixá-la de fora (risco de falso positivo pesa mais que falso negativo).

REGRAS GERAIS:
- Extraia SOMENTE o que apareça de forma explícita no texto.
- Não faça inferências, não complete ausências, não invente nomes.
- Use [] quando não houver ocorrências.
- Remova duplicatas (mantendo apenas a primeira ocorrência).
- Mantenha os nomes o mais próximos possível do texto original.
- LEIA TODO O TEXTO DO INÍCIO AO FIM: pessoas, empresas e fraudes podem aparecer em qualquer trecho da notícia (título, primeiros parágrafos, meio do texto, aspas e últimos parágrafos). Não pare a leitura após encontrar itens nos primeiros parágrafos e não pule partes do texto. Faça varredura completa de todo o conteúdo antes de responder.
- ORDEM DE EXTRAÇÃO: as listas de pessoas e cargos devem seguir a ordem em que as
  pessoas e cargos aparecem PRIMEIRA VEZ no texto da notícia (do início para o fim),
  inclusive para pessoas que aparecem apenas no título. Nunca reordene por outro
  critério (alfabético, tipo de pessoa, etc.).
- O índice de "cargo" deve corresponder ao índice de "pessoas" (mesma posição na lista).
- A resposta deve ser APENAS um JSON válido.

FORMATO DE RESPOSTA (apenas JSON):
{{
  "pessoas": ["Nome 1", "Nome 2"],
  "cargo": ["cargo 1", ""],
  "empresas": ["Empresa A", "Empresa B"],
  "municipios": ["Município X", "Município Y"],
  "fraudes": ["fraude em licitação", "direcionamento de licitação"]
}}

Texto da notícia:
\"\"\"{text}\"\"\"

Responda APENAS com o JSON válido, sem texto adicional.
"""

        try:
            print(f"[DEBUG] texto da notícia: {len(text)} caracteres")
            response = self.llm.invoke([HumanMessage(content=prompt)])
            result = response.content.strip()
            print(f"[DEBUG] resposta LLM (primeiros 300 chars): {result[:300]}")
            return self._parse_json_response(result, default)
        except LLMExtractionError:
            raise
        except Exception as e:
            print(f"[Erro na Extração] {e}")
            import traceback
            traceback.print_exc()
            raise LLMExtractionError(f"Falha na chamada ao LLM/Ollama: {e}") from e

    def _parse_json_response(self, result_str: str, default: Dict) -> Dict:
        if result_str.startswith("```json"):
            result_str = result_str[7:]
        if result_str.startswith("```"):
            result_str = result_str[3:]
        if result_str.endswith("```"):
            result_str = result_str[:-3]
        result_str = result_str.strip()

        try:
            data = json.loads(result_str)
        except json.JSONDecodeError:
            print(f"Falha ao decodificar JSON. Início: {result_str[:80]!r}")
            raise LLMExtractionError(f"Resposta sem JSON válido. Início: {result_str[:80]!r}")

        out = {}

        # Processa pessoas: lista de strings
        pessoas_raw = data.get("pessoas", [])
        nomes = []
        for p in pessoas_raw:
            if isinstance(p, str):
                nomes.append(p.strip())
            elif isinstance(p, dict):
                nomes.append(str(p.get("nome", "")).strip())
            elif p is not None:
                nomes.append(str(p).strip())
        out["pessoas"] = _clean_list(nomes)

        # Processa cargo: lista de strings, alinhada com pessoas
        cargos_raw = data.get("cargo", [])
        cargos = []
        for c in cargos_raw:
            if isinstance(c, str):
                cargos.append(c.strip())
            elif isinstance(c, dict):
                cargos.append(str(c.get("cargo", "")).strip())
            elif c is not None:
                cargos.append(str(c).strip())

        # Alinha cargo com pessoas: mesmo tamanho, preenchendo com "" onde faltar
        if len(cargos) < len(out["pessoas"]):
            cargos = cargos + [""] * (len(out["pessoas"]) - len(cargos))
        elif len(cargos) > len(out["pessoas"]):
            cargos = cargos[:len(out["pessoas"])]
        out["cargo"] = cargos

        # Empresas, municípios e fraudes: listas de strings simples
        for key in ["empresas", "municipios", "fraudes"]:
            value = data.get(key, [])
            if isinstance(value, str):
                value = [value] if value.strip() else []
            elif isinstance(value, (int, float)):
                value = [str(value)]
            elif not isinstance(value, list):
                value = []
            out[key] = _clean_list(value)

        return out

# ===========================
# PROCESSAMENTO DO DATASET
# ===========================
def ler_csv(caminho: Path) -> List[Dict]:
    linhas = []
    with open(caminho, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            linhas.append(row)
    return linhas

def carregar_saida_existente(caminho: Path) -> Dict:
    if caminho.exists():
        try:
            return json.loads(caminho.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}

def salvar_saida(caminho: Path, dados: Dict):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")

def salvar_csv(caminho: Path, dados: Dict, linhas_csv: List[Dict]):
    """Exporta as extrações para CSV com uma linha por documento."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # Monta URL -> índice do CSV para pegar título/data
    url_para_row = {}
    for row in linhas_csv:
        url_para_row[row.get("url", "")] = row

    saida_csv = []
    for url, ext in dados.items():
        row = url_para_row.get(url, {})
        pessoas = ext.get("pessoas", [])
        cargos = ext.get("cargo", [])
        empresas = ext.get("empresas", [])
        municipios = ext.get("municipios", [])
        fraudes = ext.get("fraudes", [])
        # Alinha pessoas/cargo para o CSV (mesmo tamanho)
        max_len = max(len(pessoas), len(cargos))
        p_list = pessoas + [""] * (max_len - len(pessoas))
        c_list = cargos + [""] * (max_len - len(cargos))
        for i in range(max_len):
            saida_csv.append({
                "url": url,
                "titulo": row.get("title", ""),
                "data": row.get("date_publication", ""),
                "indice": i,
                "pessoa": p_list[i] if i < len(p_list) else "",
                "cargo": c_list[i] if i < len(c_list) else "",
                "empresas": "; ".join(empresas),
                "municipios": "; ".join(municipios),
                "fraudes": "; ".join(fraudes),
                "erro": ext.get("erro", ""),
            })
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["url", "titulo", "data", "indice", "pessoa", "cargo", "empresas", "municipios", "fraudes", "erro"])
        writer.writeheader()
        writer.writerows(saida_csv)

def carregar_base() -> List[Dict]:
    if BASE_JSON.exists():
        try:
            with open(BASE_JSON, encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            return []
    return []

def _norm_set(items):
    return {_strip_accents(str(i).lower()).strip() for i in items if str(i).strip()}

def comparar_com_base(llm: Dict[str, List[str]], doc_base: Dict) -> Dict[str, Dict[str, int]]:
    """Compara extração LLM com ground truth do base_processada.json."""
    attrs = ["pessoas", "empresas", "municipios", "fraudes"]
    resultado = {}
    for attr in attrs:
        gt = _norm_set(doc_base.get(attr, []))
        pred = _norm_set(llm.get(attr, []))
        tp = len(pred & gt)
        fp = len(pred - gt)
        fn = len(gt - pred)
        resultado[attr] = {"tp": tp, "fp": fp, "fn": fn}
    return resultado

def main():
    if not INPUT_CSV.exists():
        print(f"CSV não encontrado: {INPUT_CSV}")
        return

    linhas = ler_csv(INPUT_CSV)
    total_disponivel = len(linhas)
    limite = EXTRACTOR_LIMIT if EXTRACTOR_LIMIT > 0 else total_disponivel
    linhas = linhas[:limite]
    print(f"Total de linhas no CSV: {total_disponivel}")
    print(f"Processando: {limite} notícias")

    base = carregar_base()
    base_por_id = {d["id"]: d for d in base}

    extrator = FeatureExtractor()
    saida = carregar_saida_existente(OUTPUT_JSON)
    processados = set(saida.keys())

    contador_salvo = 0
    SALVAR_CADA = 5

    # Acumuladores de métricas
    total_metricas = {"pessoas": {"tp": 0, "fp": 0, "fn": 0},
                      "empresas": {"tp": 0, "fp": 0, "fn": 0},
                      "municipios": {"tp": 0, "fp": 0, "fn": 0},
                      "fraudes": {"tp": 0, "fp": 0, "fn": 0}}

    for i, row in enumerate(linhas):
        # Usa url como chave estável (se existir), senão índice
        chave = row.get("url") or str(i)
        if chave in processados:
            continue

        doc_id = i
        doc_base = base_por_id.get(doc_id, {})

        titulo_txt = row.get("title") or ""
        texto_txt = row.get("text") or ""
        # Título e texto são concatenados (título primeiro, separado por linha
        # em branco) para que a LLM analise a notícia completa.
        texto = "\n\n".join(t.strip() for t in (titulo_txt, texto_txt) if t and t.strip())
        if not texto.strip():
            saida[chave] = {"pessoas": [], "cargo": [], "empresas": [], "municipios": [], "fraudes": [], "fonte": "texto_vazio"}
            contador_salvo += 1
            if contador_salvo % SALVAR_CADA == 0:
                salvar_saida(OUTPUT_JSON, saida)
                salvar_csv(OUTPUT_CSV, saida, linhas)
            continue

        try:
            resultado = extrator.extract(texto)
            resultado["fonte"] = row.get("url", "")
            resultado["titulo"] = row.get("title", "")
            resultado["data"] = row.get("date_publication", "")
            saida[chave] = resultado
            contador_salvo += 1

            # Compara com base para métricas
            comp = comparar_com_base(resultado, doc_base)
            for attr in ["pessoas", "empresas", "municipios", "fraudes"]:
                total_metricas[attr]["tp"] += comp[attr]["tp"]
                total_metricas[attr]["fp"] += comp[attr]["fp"]
                total_metricas[attr]["fn"] += comp[attr]["fn"]

            if contador_salvo % SALVAR_CADA == 0:
                salvar_saida(OUTPUT_JSON, saida)
                salvar_csv(OUTPUT_CSV, saida, linhas)
                print(f"[{i+1}/{limite}] OK (salvo): {chave[:80]}")
            else:
                print(f"[{i+1}/{limite}] OK: {chave[:80]}")
        except LLMExtractionError as e:
            saida[chave] = {"pessoas": [], "cargo": [], "empresas": [], "municipios": [], "fraudes": [], "erro": str(e), "fonte": row.get("url", "")}
            contador_salvo += 1
            if contador_salvo % SALVAR_CADA == 0:
                salvar_saida(OUTPUT_JSON, saida)
                salvar_csv(OUTPUT_CSV, saida, linhas)
                print(f"[{i+1}/{limite}] ERRO (salvo): {chave[:80]} -> {e}")
            else:
                print(f"[{i+1}/{limite}] ERRO: {chave[:80]} -> {e}")

    # Salva o restante que não atingiu o múltiplo de 5
    salvar_saida(OUTPUT_JSON, saida)
    salvar_csv(OUTPUT_CSV, saida, linhas)

    # Relatório de métricas
    print("\n" + "=" * 70)
    print("RELATÓRIO DE EFICIÊNCIA (comparado com base_processada.json)")
    print("=" * 70)
    gt_tp = gt_fp = gt_fn = 0
    for attr in ["pessoas", "empresas", "municipios", "fraudes"]:
        m = total_metricas[attr]
        tp, fp, fn = m["tp"], m["fp"], m["fn"]
        gt_tp += tp; gt_fp += fp; gt_fn += fn
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f = 2 * p * r / (p + r) if (p + r) else 0.0
        print(f"{attr.upper():10s} | TP={tp:3d}  FP={fp:3d}  FN={fn:3d}  | P={p:.3f}  R={r:.3f}  F1={f:.3f}")
    print("-" * 70)
    p = gt_tp / (gt_tp + gt_fp) if (gt_tp + gt_fp) else 0.0
    r = gt_tp / (gt_tp + gt_fn) if (gt_tp + gt_fn) else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    print(f"{'TOTAL':10s} | TP={gt_tp:3d}  FP={gt_fp:3d}  FN={gt_fn:3d}  | P={p:.3f}  R={r:.3f}  F1={f:.3f}")
    print("=" * 70)

    print(f"\nConcluído. Saída em: {OUTPUT_JSON}")
    print(f"Total de registros processados nesta execução: {contador_salvo}")

if __name__ == "__main__":
    main()
