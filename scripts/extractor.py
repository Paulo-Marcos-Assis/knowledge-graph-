import os
import json
import re
import unicodedata
from typing import Dict, List, Optional
import httpx
from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage

# ===========================
# MONKEY PATCH: Desabilita verificação SSL no httpx
# ===========================
# Necessário porque o Ollama usa certificados auto-assinados
_original_client_init = httpx.Client.__init__

def _patched_client_init(self, *args, **kwargs):
    kwargs['verify'] = False
    return _original_client_init(self, *args, **kwargs)

httpx.Client.__init__ = _patched_client_init

# ===========================
# CONFIGURAÇÕES (Carregadas de Var. de Ambiente ou Padrão)
# ===========================
OLLAMA_HOST = os.getenv('OLLAMA_HOST', 'https://ollama.ceos.ufsc.br') #'http://localhost:11434')
SELECTED_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.8:27b") #"qwen3.5:latest"
LLM_TEMPERATURE = 0

# ===========================
# EXCEÇÕES
# ===========================
class LLMExtractionError(Exception):
    """
    Erro na execução/chamada do modelo LLM (Ollama): falha de transporte ou
    inicialização, ou resposta sem JSON válido. Deve ir para a fila de erro do
    processor (a notícia NÃO pode ser inserida com extração vazia silenciosa).
    """

# ===========================
# FUNÇÕES AUXILIARES
# ===========================
class NumeroEditalNormalizer:
    """
    Normalizador padrão da equipe (quality-checker/utils/numero_edital_normalizer.py).
    Extrai o par "sequencial/ano" mesmo de textos "sujos" (ex.: "Numero do Edital 959/2023"
    -> "959/2023"; "Dispensa ... 283/SMLCP/SULIC/2023" -> "283/2023").
    """

    # Padrão de anos válidos (2019-2026, com suporte a 2 e 4 dígitos)
    YEAR_4D = r'2019|202[0-6]'  # Anos de 4 dígitos
    YEAR_2D = r'19|2[0-6]'      # Anos abreviados (19, 20-26)
    YEAR_ALL = rf'{YEAR_4D}|{YEAR_2D}'  # Todos os formatos de ano

    # Regex para validar anos de 4 dígitos (usado no fallback)
    VALID_YEAR_PATTERN = re.compile(rf'^({YEAR_4D})$')

    # Padrão principal: número/ano ou número-número/ano
    # Exemplos: "007/21", "01-003/21", "PE-022.21"
    NUMERO_ANO_PATTERN = re.compile(rf'(\d+)(?:-(\d+))?\s*[/.]\s*({YEAR_ALL})(?:\D|$)')

    # Padrão ano/número: ano vem primeiro, com prefixo opcional
    # Exemplos: "21/00473", "02-2021/008"
    ANO_NUMERO_PATTERN = re.compile(rf'(?:^|\D)(?:(\d+)-)?({YEAR_ALL})\s*[/.]\s*(\d+)(?:\D|$)')

    # Padrão específico E{ano}_{tipo}_{número}
    # Exemplos: "E23_DL_10", "E21_PE_60"
    E_PATTERN = re.compile(rf'E({YEAR_2D})_[A-Z]+_?(\d+)')

    @staticmethod
    def normalize_numero_edital(numero_edital: str):
        """
        Normaliza o numero_edital extraindo sequencial e ano.
        Retorna "sequencial/ano" (str) ou None se não conseguir.
        """
        match_numero_ano = NumeroEditalNormalizer.NUMERO_ANO_PATTERN.search(numero_edital)
        match_ano_numero = NumeroEditalNormalizer.ANO_NUMERO_PATTERN.search(numero_edital)

        if match_numero_ano:
            len_numero_ano = len(match_numero_ano.group(3))
            len_ano_numero = len(match_ano_numero.group(2)) if match_ano_numero else 0
            # Se ambos têm anos de 2 dígitos, é ambíguo - retorna None
            if len_numero_ano == 2 and len_ano_numero == 2:
                return None
            if len_numero_ano != 2 or len_ano_numero != 4:
                if match_numero_ano.group(2):
                    return None
                sequencial_edital = int(match_numero_ano.group(1))
                ano = NumeroEditalNormalizer._to_full_year(match_numero_ano.group(3))
                return f"{sequencial_edital}/{ano}"

        if match_ano_numero:
            if match_ano_numero.group(1):
                return None
            sequencial_edital = int(match_ano_numero.group(3))
            ano = NumeroEditalNormalizer._to_full_year(match_ano_numero.group(2))
            return f"{sequencial_edital}/{ano}"

        if match := NumeroEditalNormalizer.E_PATTERN.search(numero_edital):
            sequencial_edital = int(match.group(2))
            ano = NumeroEditalNormalizer._to_full_year(match.group(1))
            return f"{sequencial_edital}/{ano}"

        # Fallback: últimos 4 dígitos como ano
        digits = ''.join(c for c in numero_edital if c.isdigit())
        if len(digits) >= 5 and NumeroEditalNormalizer.VALID_YEAR_PATTERN.match(digits[-4:]):
            sequencial_edital = int(digits[:-4])
            ano = int(digits[-4:])
            return f"{sequencial_edital}/{ano}"

        return None

    @staticmethod
    def _to_full_year(ano_str: str) -> int:
        """Converte ano de 2 dígitos para 4 dígitos (ex: '21' -> 2021)."""
        return int("20" + ano_str) if len(ano_str) == 2 else int(ano_str)


def normalize_edital(edital_str: Optional[str]) -> Optional[str]:
    """
    Normaliza o número de edital extraído pela LLM usando o normalizador padrão
    da equipe (NumeroEditalNormalizer). Extrai corretamente o par "sequencial/ano"
    mesmo de textos "sujos" (ex.: "Numero do Edital 959/2023" -> "959/2023").
    Quando não é possível normalizar, mantém o texto original (para não perder a extração).
    """
    if edital_str is None:
        return None
    edital_str = str(edital_str).strip()
    normalizado = NumeroEditalNormalizer.normalize_numero_edital(edital_str)
    return normalizado if normalizado else edital_str

def _strip_accents(text: str) -> str:
    """Remove acentos e converte para minúsculo para comparação case-insensitive."""
    return ''.join(
        c for c in unicodedata.normalize('NFKD', text)
        if not unicodedata.combining(c)
    ).lower().strip()

def normalize_ente(ente_str: str) -> str:
    """
    Normaliza o ente extraído para compatibilidade com o banco PostgreSQL.
    
    Converte variações comuns que o LLM pode retornar para o formato aceito
    na tabela 'ente': 'Estado de Santa Catarina'.
    
    Exemplos:
    - "Santa Catarina" -> "Estado de Santa Catarina"
    - "Governo do Estado" -> "Estado de Santa Catarina"
    - "Governo Estadual" -> "Estado de Santa Catarina"
    - "Governo de Santa Catarina" -> "Estado de Santa Catarina"
    - "Estado de Santa Catarina" -> "Estado de Santa Catarina" (mantém)
    """
    if not ente_str:
        return ente_str
    
    normalized = _strip_accents(ente_str)
    
    EQUIVALENTES_ESTADUAIS = {
        'santa catarina',
        'governo do estado',
        'governo estadual',
        'governo de santa catarina',
        'estado de santa catarina',
        'estado sc',
        'governo do estado de santa catarina',
    }
    
    if normalized in EQUIVALENTES_ESTADUAIS:
        return "Estado de Santa Catarina"
    
    return ente_str

def normalize_modalidade(modalidade_str: str) -> str:
    """
    Normaliza a modalidade extraída para compatibilidade com o banco PostgreSQL.
    
    Termos da Lei 14.133/2021 que substituíram 'dispensa de licitação' são
    convertidos para o termo aceito na tabela 'modalidade_licitacao'.
    
    Exemplos:
    - "contratação emergencial" -> "dispensa de licitação"
    - "contratação direta" -> "dispensa de licitação"
    - "Dispensa de Licitação" -> "dispensa de licitação" (mantém)
    """
    if not modalidade_str:
        return modalidade_str
    
    normalized = _strip_accents(modalidade_str)
    
    EQUIVALENTES_DISPENSA = {
        'contratacao emergencial',
        'contratacao direta',
        'compra direta',
    }
    
    if normalized in EQUIVALENTES_DISPENSA:
        return "dispensa de licitação"
    
    return modalidade_str

# ===========================
# CLASSE PRINCIPAL
# ===========================
class FeatureExtractor:
    def __init__(self):
        print(f"Feature Extractor configurado para usar Ollama em {OLLAMA_HOST} (modelo: {SELECTED_MODEL})")
        self.llm = None
        self._llm_initialized = False
    
    def _ensure_llm(self):
        """Lazy initialization do LLM - só conecta quando realmente precisar"""
        if not self._llm_initialized:
            print(f"Conectando ao Ollama em {OLLAMA_HOST}...")
            try:
                # Cria cliente Ollama com SSL desabilitado
                import ollama
                
                # O monkey patch do httpx já foi aplicado no import, então o cliente ollama
                # automaticamente usará httpx com verify=False
                
                self.llm = ChatOllama(
                    model=SELECTED_MODEL,
                    base_url=OLLAMA_HOST,
                    temperature=LLM_TEMPERATURE,
                    timeout=300,  # Aumentado para 5 minutos devido ao prompt longo
                    streaming=False,  # Desabilita streaming para evitar erro de parsing
                    client_kwargs={"verify": False},
                    reasoning=False  # Desabilita modo thinking (qwen3.5) para retornar JSON direto
                )
                self._llm_initialized = True
                print("Conexão com Ollama estabelecida com sucesso!")
            except Exception as e:
                print(f"ERRO ao conectar ao Ollama: {e}")
                import traceback
                traceback.print_exc()
                self.llm = None
                self._llm_initialized = True

    def extract(self, text: str) -> Dict[str, List[str]]:
        """
        Recebe o texto bruto da notícia e retorna o dicionário extraído.
        """
        default_return = {"municipio": [], "modalidade": [], "edital": [], "objeto": [], "ano_inicio": "", "ano_fim": ""}
        
        # Garante que o LLM está inicializado
        self._ensure_llm()
        
        if not self.llm:
            raise LLMExtractionError("LLM/Ollama não inicializado (falha na conexão com o modelo)")
        
        if not text or not isinstance(text, str):
            return default_return

        
        prompt_content = f"""

CONTEXTO:
Você é um especialista em análise de notícias sobre licitações públicas relacionadas ao estado de Santa Catarina (SC), Brasil.
Sua tarefa é identificar e extrair, de forma precisa e sem inferências, atributos específicos presentes **explicitamente** no texto.

Essas informações serão utilizadas posteriormente para cruzamento com bases públicas de licitações. 

----------------------------------------------------------------------
INSTRUÇÕES GERAIS:
- Leia o todo o texto da notícia.
- Extraia SOMENTE informações que apareçam de forma explícita. *EXCESSÃO*
- Não faça inferências, não complete ausências e não reformule conteúdos. *EXCESSÃO*
- Use [] quando não houver ocorrências.
- Remova duplicatas.
- A resposta deve ser APENAS um JSON válido.

----------------------------------------------------------------------
1) município / ente:

O objetivo é encontrar o município, órgão ou ente responsável por expedir a licitação. Pode se enquadrar em três categorias. Identifique o correto e extraia a informação conforme as regras abaixo:
-> CONSÓRCIOS PÚBLICOS (INTERMUNICIPAIS); ESTADO DE SANTA CATARINA; MUNICÍPIOS (PREFEITURAS, CÂMARAS E ÓRGÃOS LOCAIS)

Portanto: **Identifique e extraia o(s) município(s) ou ente(s) que o texto da notícia aborda**.

REGRAS - IDENTIFICAÇÃO DO ENTE LICITANTE (MUNICÍPIO, ESTADO OU CONSÓRCIO PÚBLICO):

*Se a licitação for específica de uma cidade, retorne apenas o NOME DO MUNICÍPIO.*
*Se o texto mencionar "Estado de Santa Catarina";"Governo do Estado" ou "Governo Estadual", retorne "Estado de Santa Catarina"
*Se a licitação for expedida por um consórcio público (associação de municípios ou entes), o "dono" da licitação é o consórcio.*

**Considerações:**
- Se o texto mencionar vários municípios, mas um deles for claramente o principal, aquele que publicou o edital de licitação, então retorne apenas o município principal. 
- Se o texto mencionar diversos municípios e todos tiverem a mesma importância, retorne a lista com todos os municípios
- Se no texto não houver menção de nenhum município, não retorne nada (vazio que será preenchido por [])
- Se houver menção de municípios que não são do estado de Santa Catarina, não retorne nada (vazio que será preenchido por [])

- Normalizações:
  - Remova expressões como "cidade de" ou "município de".
  - Mantenha apenas o nome principal.
  - Exemplo: "cidade de Florianópolis" -> "Florianópolis"
  - Para licitações estaduais: "Governo do Estado" -> "Estado de Santa Catarina"
  
### Exemplo few-shot:

Notícia 1:
"a polícia civil de santa catarina, por meio da 5ª delegacia especializada no combate à corrupção (5ª decor/chapecó), deflagrou uma operação na data de hoje, 02/05/2024, que resultou no cumprimento de nove mandados de busca e apreensão e três mandados de prisão nos municípios de quilombo/sc, são lourenço do oeste/sc e pato branco/pr.

a ação é um desdobramento da investigação de supostas fraudes em licitações no setor de obras do município de quilombo/sc, além de outras infrações penais correlatas, como formação de organização criminosa, lavagem de dinheiro e advocacia administrativa.
"
Note que: pelo eixo da fraude ser o municíio de quilombo/sc "*supostas fraudes em licitações no setor de obras do município de quilombo/sc*",a saída esperada nesse caso é:

Saída esperada:
{{
  "municipio": ["quilombo"]
}}

Notícia 2:
"Operação mira 18 prefeituras de Santa Catarina por suspeita de fraude (...) a CNN apurou que 18 prefeituras do estado são alvos de busca e apreensão. São elas: São Miguel do Oeste, Guaraciaba, São José do Cedro, Bom Jesus do Oeste, Princesa, Bandeirantes, Flor do Sertão, São João do Oeste, Santa Helena, Sul Brasil, Descanso, Riqueza, Mondaí, Cordilheira Alta, Jardinópolis, Rio Fortuna, Águas Mornas e Antônio Carlos."

Saída esperada:
{{
  "municipio": ["São Miguel do Oeste", "Guaraciaba", "São José do Cedro", "Bom Jesus do Oeste", "Princesa", "Bandeirantes", "Flor do Sertão","São João do Oeste", "Santa Helena", "Sul Brasil", "Descanso", "Riqueza", "Mondaí", "Cordilheira Alta", "Jardinópolis", "Rio Fortuna", "ÁguasMornas", "Antônio Carlos"]
}}

Notícia 3 (LICITAÇÃO ESTADUAL - órgãos estaduais):
"O MPSC investiga irregularidades no pregão eletrônico 271/2023 destinado à contratação de empresa aérea especializada para locação de aeronaves. Interessados: Secretaria de Estado da Saúde – SES, Secretaria de Estado da Administração – SEA. O processo tramitou na Casa Militar e no Corpo de Bombeiros Militar de Santa Catarina."

Saída esperada:
{{
  "municipio": ["Estado de Santa Catarina"]
}}

Note que: a presença de "Secretaria de Estado da Saúde", "Secretaria de Estado da Administração", indica que é uma licitação ESTADUAL, não municipal.

----------------------------------------------------------------------
2) modalidade:
Extraia a modalidade de licitação **somente se claramente corresponder a alguma das que seguem: **

"Convite"
"Tomada de Preços"
"Concorrência"
"Concorrência Presencial"
"Concorrência Eletrônica"
"Leilão"
"Leilão Presencial"
"Leilão Eletrônico"
"Concurso" (apenas quando modalidade de licitação, não para concurso público)
"Pregão Presencial"
"Pregão Eletrônico"
"Pregão"
"Dispensa de Licitação"
"Inexigibilidade de Licitação"
"Regime Diferenciado de Contratação (RDC)"
"Procedimento Licitatório Lei 13.303/06"
"Chamada Pública"
"Pré-qualificação"
"Credenciamento"
"Manifestação de Interesse"
"Diálogo Competitivo"
"Contrato"
"Outras"


REGRAS DE NORMALIZAÇÃO:
- Converter plurais para singular (ex: "pregões" -> "pregão").
- "dispensa" (singular ou plural) -> normalizar para "dispensa de licitação".
- "concorrência pública" -> normalizar para apenas "concorrência".
- "concorrência" -> só extraia quando for CERTEZA que refere-se à modalidade.

O QUE IGNORAR (NÃO EXTRAIR EM NENHUMA HIPÓTESE):
- “registro de preço” ou “sistema de registro de preço”.
- “pregão público” (termo genérico).
- “concorrência” usada no sentido de competição (ex: “frustrar a concorrência”).
- “concurso” usado para seleção de pessoal (ex: "concurso público para cargos").

----------------------------------------------------------------------
3) edital:
- Extraia TODOS os números de editais mencionados no texto, incluindo editais de diferentes modalidades (pregão, dispensa, inexigibilidade, tomada de preços, etc.).
- Se houver múltiplos editais no texto, extraia todos eles em uma lista separada por vírgula.
- Normalizar para formato "NUMERO/ANO", removendo prefixos como siglas de órgãos.
- Exemplos:
  - "Edital nº 123/2023" -> "123/2023"
  - "pregão número 24 de 2022" -> "24/2022"
  - "Dispensa de Licitação nº 283/SMLCP/SULIC/2023" -> "283/2023"
  
- Se um edital for mencionado múltiplas vezes, inclua apenas uma vez (sem duplicatas).

----------------------------------------------------------------------
4) objeto:

**OBJETIVO:** Extrair a descrição COMPLETA do objeto da licitação, usando as PALAVRAS DA NOTÍCIA, não invente ou substitua termos

**REGRAS CRÍTICAS:**
Identifique e extraia:
  - A FINALIDADE da contratação (o que está sendo licitado)
  - O TIPO de objeto (serviço / obra / aquisição de material)
  - Especificações técnicas relevantes (marcas, modelos, quantidades) quando presentes

- NÃO inclua informações que não descrevem o objeto (ex: o tipo da fraude, a fraude, nome de investigados, datas do processo, valor pago)

**O QUE NÃO FAZER:**
- NÃO reduzir a uma palavra ou frase genérica
- NÃO inventar termos que não estão na notícia
- NÃO extrair além daquilo que descreve o objeto licitado (não extraia fraude de; fraude em, etc.)

**não extraia fraude de; fraude em. Para o atributo objeto somente interessa o objeto licitado.**

### EXEMPLOS FEW-SHOT:

**Exemplo 1 — A notícia descreve com linguagem jornalística:**
Notícia: "A Prefeitura de Campos Novos publicou pregão eletrônico para adquirir concreto asfáltico quente, material que será usado nos serviços de tapa-buraco nas ruas da cidade."

CORRETO (usa as palavras da notícia, completo):
{{
  "objeto": ["adquirir concreto asfáltico quente para os serviços de tapa-buraco nas ruas da cidade"]
}}

ERRADO (muito resumido):
{{
  "objeto": ["concreto asfáltico"]
}}

**Exemplo 2 — A notícia descreve com palavras próximas ao edital:**
Notícia: "A dispensa de licitação tinha como objetivo a contratação de empresa para aquisição de peças para a realização da manutenção dos implementos agrícolas da Secretaria de Agricultura."

CORRETO:
{{
  "objeto": ["contratação de empresa para aquisição de peças para a realização da manutenção dos implementos agrícolas da Secretaria de Agricultura"]
}}

ERRADO (resumido):
{{
  "objeto": ["compra de peças de reposição para maquinário agrícola"]
}}

**Exemplo 3 — Objeto com especificações técnicas detalhadas:**
Notícia: "O processo licitatório tinha como objeto a contratação de empresa, mediante dispensa de licitação, para prestação de serviço de seguro total dos equipamentos da usina de asfalto, por item, quais sejam: Usina de Asfalto Móvel 20-40 Ton/h, ano de fabricação 2018 Tanque bipartido - Diesel - Pesagem Ind. 380V; Vibroacabadora de Asfalto, marca CIBER, modelo AF 4000, sobre esteiras."

CORRETO (incluir todos os detalhes técnicos):
{{
  "objeto": ["contratação de empresa para prestação de serviço de seguro total dos equipamentos da usina de asfalto, por item: Usina de Asfalto Móvel 20-40 Ton/h, ano de fabricação 2018 Tanque bipartido - Diesel - Pesagem Ind. 380V; Vibroacabadora de Asfalto, marca CIBER, modelo AF 4000, sobre esteiras"]
}}

ERRADO (perdeu os detalhes técnicos):
{{
  "objeto": ["serviço de seguro dos equipamentos da usina de asfalto"]
}}

----------------------------------------------------------------------
5) ano_inicio e ano_fim:

- **O objetivo é encontrar o ANO ou PERÍODO em que a licitação/fraude ocorreu**
- **Identifique e extraia o ANO em que a licitação ocorreu, se for possível identificar;
- **Se for mencionado um período, retorne o ano inicial e o ano final mencionados no texto**

- As extrações devem ser preenchidas como valores dentro das aspas vazias  "ano_inicio": "", "ano_fim": ""

Considerações:

- **O ANO A SER IDENTIFICADO É O ANO QUE POSSA TORNAR POSSÍVEL A IDENTIFICAÇÃO DA LICITAÇÃO. NÃO É O ANO DA PUBLICAÇÃO DA NOTÍCIA!**
- **Se o texto mencionar apenas UM ano, retorne esse ano tanto em "ano_inicio" quanto em "ano_fim"**
- **Se o texto mencionar um PERÍODO (ex: "entre 2021 e 2024"), retorne:**
  - "ano_inicio": o ano MAIS ANTIGO (ex: "2021")
  - "ano_fim": o ano MAIS RECENTE (ex: "2024")
- **Se o texto mencionar MÚLTIPLOS anos isolados (ex: "2018, 2020 e 2022"), retorne:**
  - "ano_inicio": o ano MAIS ANTIGO
  - "ano_fim": o ano MAIS RECENTE
  
- Se não houver menção de data, deixe ambos os campos vazios

- Normalizações:
  - Remova expressões como "no ano de", "em", "no mês de", etc.
  - Mantenha apenas o número do ano (4 dígitos)
  - Exemplos:
    * "o edital aconteceu em 2022" -> ano_inicio: "2022", ano_fim: "2022"
    * "fraudes entre 2021 e 2024" -> ano_inicio: "2021", ano_fim: "2024"
    * "licitações de 2018, 2020 e 2022" -> ano_inicio: "2018", ano_fim: "2022"
- Formato: string de 4 dígitos (ex: "2022")

**EXEMPLOS:**

Notícia: "TCE aponta fraude em licitação de 2022"
{{
  "ano_inicio": "2022",
  "ano_fim": "2022"
}}

Notícia: "Investigação abrange licitações entre 2020 e 2023"
{{
  "ano_inicio": "2020",
  "ano_fim": "2023"
}}

Notícia: "Fraudes detectadas em 2018, 2020 e 2022"
{{
  "ano_inicio": "2018",
  "ano_fim": "2022"
}}

----------------------------------------------------------------------
FORMATO DE RESPOSTA:
Retorne APENAS um JSON válido, no formato:

{{
  "municipio": [],
  "modalidade": [],
  "edital": [],
  "objeto": [],
  "ano_inicio": "",
  "ano_fim": ""
}}

**IMPORTANTE - ORDEM DE CORRESPONDÊNCIA:**
Quando houver múltiplos editais/modalidades/objetos, mantenha a ORDEM DE CORRESPONDÊNCIA entre eles:
- O primeiro item em "modalidade" deve corresponder ao primeiro item em "edital" e "objeto"
- O segundo item em "modalidade" deve corresponder ao segundo item em "edital" e "objeto"
- E assim sucessivamente

Exemplo:
Se a notícia menciona:
1. "Dispensa de Licitação nº 283/2023 para contratação de serviços de TI"
2. "Pregão Eletrônico nº 58/2024 para compra de software"

A saída deve ser:
{{
  "modalidade": ["dispensa de licitação", "pregão eletrônico"],
  "edital": ["283/2023", "58/2024"],
  "objeto": ["contratação de serviços de TI", "compra de software"]
}}

Se um atributo não tiver correspondente, use string vazia "" na posição correspondente para manter o alinhamento.

Texto da notícia:
\"\"\"{text}\"\"\"

Responda APENAS com o JSON válido, sem texto adicional.
"""
        # ==============================================================================

        try:
            # Invoca o LLM com uma única mensagem humana (seu prompt completo)
            print(f"[DEBUG] Tamanho do prompt: {len(prompt_content)} caracteres")
            print(f"[DEBUG] Tamanho do texto da notícia: {len(text)} caracteres")
            print("[DEBUG] Iniciando chamada ao LLM...")
            
            response = self.llm.invoke([HumanMessage(content=prompt_content)])
            
            print("[DEBUG] LLM respondeu! Processando resposta...")
            result = response.content.strip()
            print(f"[DEBUG] Resposta da LLM (primeiros 500 chars): {result[:500]}")
            print(f"[DEBUG] Tamanho total da resposta: {len(result)} caracteres")
            
            return self._parse_json_response(result, default_return)

        except LLMExtractionError:
            raise
        except Exception as e:
            # Falha na execução/chamada do modelo (Ollama): não pode ser tratada
            # como extração vazia — a notícia não deve ser inserida sem o LLM.
            print(f"[Erro na Extração] {e}")
            import traceback
            traceback.print_exc()
            raise LLMExtractionError(f"Falha na chamada ao LLM/Ollama: {e}") from e

    def _parse_json_response(self, result_str: str, default_return: Dict) -> Dict:
        """
        Limpa e valida o JSON retornado pelo modelo.
        """
        # Limpeza de blocos de código Markdown (comum em LLMs)
        if result_str.startswith("```json"):
            result_str = result_str[7:]
        if result_str.startswith("```"):
            result_str = result_str[3:]
        if result_str.endswith("```"):
            result_str = result_str[:-3]
        
        result_str = result_str.strip()

        try:
            data = json.loads(result_str)
            
            # Garante a estrutura de saída
            out = {}
            
            # Processa campos de lista
            for key in ["municipio", "modalidade", "edital", "objeto"]:
                value = data.get(key, [])
                
                # Força formato de lista de strings
                if isinstance(value, str):
                    value = [value] if value.strip() else []
                elif isinstance(value, (int, float)):
                    value = [str(value)]
                elif not isinstance(value, list):
                    value = []

                # Remove duplicatas e strings vazias
                clean_list = []
                seen = set()
                for item in value:
                    s = str(item).strip()
                    # Remove aspas duplas ou simples no início e fim
                    s = s.strip('"').strip("'").strip()
                    if s and s not in seen:
                        clean_list.append(s)
                        seen.add(s)
                
                out[key] = clean_list
            
            # Processa campos de string (ano_inicio, ano_fim)
            for key in ["ano_inicio", "ano_fim"]:
                value = data.get(key, "")
                
                # Converte para string se necessário
                if isinstance(value, list):
                    # Se LLM retornou lista, pega o primeiro elemento
                    value = value[0] if value else ""
                
                # Remove aspas duplas ou simples no início e fim
                value = str(value).strip().strip('"').strip("'").strip()
                
                out[key] = value

            # Aplica normalização específica de editais
            out['edital'] = [normalize_edital(e) for e in out.get('edital', []) if e]

            # Aplica normalização específica de entes (município/estado)
            out['municipio'] = [normalize_ente(m) for m in out.get('municipio', []) if m]

            # Aplica normalização específica de modalidades
            out['modalidade'] = [normalize_modalidade(m) for m in out.get('modalidade', []) if m]

            return out

        except json.JSONDecodeError:
            print(f"Falha ao decodificar JSON. Início da resposta: {result_str[:50]}...")
            raise LLMExtractionError(
                f"Resposta do modelo sem JSON válido. Início: {result_str[:80]!r}"
            )

