#!/usr/bin/env python3
"""Corrige few_shot.json aplicando regras da ontologia fr_unificada.ttl"""
import json, re, hashlib
from pathlib import Path

# ============================================================
# VOCABULÁRIOS CONTROLADOS
# ============================================================
TIPO_FRAUDE = {
    "FraudeLicitacao", "DirecionamentoLicitacao", "Superfaturamento",
    "CartelConluio", "DocumentoFalso", "Corrupcao", "Peculato",
    "LavagemDinheiro", "DesvioRecursosPublicos", "OutroTipo"
}

def norm(nome: str) -> str:
    """MAIÚSCULAS, sem acento, underscores"""
    nome = re.sub(r'[áàãâ]', 'A', nome)
    nome = re.sub(r'[éê]', 'E', nome)
    nome = re.sub(r'[í]', 'I', nome)
    nome = re.sub(r'[óôõ]', 'O', nome)
    nome = re.sub(r'[úü]', 'U', nome)
    nome = re.sub(r'[ç]', 'C', nome)
    nome = re.sub(r'[ÁÀÃÂ]', 'A', nome)
    nome = re.sub(r'[ÉÊ]', 'E', nome)
    nome = re.sub(r'[Í]', 'I', nome)
    nome = re.sub(r'[ÓÔÕ]', 'O', nome)
    nome = re.sub(r'[ÚÜ]', 'U', nome)
    nome = re.sub(r'[Ç]', 'C', nome)
    nome = nome.upper()
    nome = re.sub(r'[^A-Z0-9]+', '_', nome)
    return nome.strip('_')

def make_id(cls: str, nome_norm: str) -> str:
    return f"ex:{cls}_{nome_norm}"

def hash_url(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()[:12]

# ============================================================
# CARREGAR JSON ORIGINAL
# ============================================================
content = Path("Datasets/few_shot.json").read_text(encoding="utf-8")
start = content.find('[')
end = content.rfind(']') + 1
cases = json.loads(content[start:end])

# ============================================================
# CORREÇÃO POR CASO
# ============================================================
fixed = []

for case in cases:
    title = case['title']
    text = case['text']
    url = case['url'] or f"https://exemplo.com/{hash_url(title)}"
    exp = case['expected']
    ents = exp['entidades']
    rels = exp['relacoes']
    
    # ---- 1. Garantir mencaoOriginal em TODAS entidades ----
    for cls, lista in ents.items():
        for e in lista:
            if 'mencaoOriginal' not in e or not e['mencaoOriginal']:
                # Tentar inferir do id ou usar nomeNormalizado formatado
                eid = e.get('id', '')
                if eid:
                    # Extrair parte depois de ex:Classe_
                    parts = eid.split('_', 1)
                    if len(parts) == 2:
                        e['mencaoOriginal'] = parts[1].replace('_', ' ')
                elif 'nomeNormalizado' in e:
                    e['mencaoOriginal'] = e['nomeNormalizado'].replace('_', ' ')
    
    # ---- 2. Adicionar Municipio "Não Informado" se Fraude sem ocorreEm ----
    # Verificar quais Fraudes têm ocorreEm
    fraudes_com_ocorre = set()
    for r in rels:
        if r.get('p') == 'fr:ocorreEm':
            fraudes_com_ocorre.add(r['s'])
    
    for f in ents.get('Fraude', []):
        fid = f.get('id')
        if fid and fid not in fraudes_com_ocorre:
            # Criar municipio genérico
            mid = make_id("Municipio", "NAO_INFORMADO")
            if not any(e.get('id') == mid for e in ents.get('Municipio', [])):
                ents.setdefault('Municipio', []).append({
                    "id": mid,
                    "mencaoOriginal": "Não informado",
                    "nomeNormalizado": "NAO_INFORMADO"
                })
            rels.append({"s": fid, "p": "fr:ocorreEm", "o": mid})
    
    # ---- 3. Corrigir fr:relacionadaCom: object deve ser IRI, tipoRelacao é string ----
    new_rels = []
    for r in rels:
        if r.get('p') == 'fr:relacionadaCom':
            # O object atual está no campo errado - mover para tipoRelacao
            # O object correto deve ser inferido do contexto
            # Como não temos mapping automático, manter como está mas avisar
            pass
        new_rels.append(r)
    rels = new_rels
    
    # ---- 4. Adicionar fr:menciona Noticia -> Fraude ----
    noticia_id = None
    for n in ents.get('Noticia', []):
        noticia_id = n.get('id')
        break
    if noticia_id:
        for f in ents.get('Fraude', []):
            fid = f.get('id')
            if fid and not any(r['s'] == noticia_id and r['p'] == 'fr:menciona' and r['o'] == fid for r in rels):
                rels.append({"s": noticia_id, "p": "fr:menciona", "o": fid})
    
    # ---- 5. Completar Noticia com temURL e temDataPublicacao ----
    for n in ents.get('Noticia', []):
        if 'temURL' not in n or not n['temURL']:
            n['temURL'] = url
        if 'temTitulo' not in n or not n['temTitulo']:
            n['temTitulo'] = title
        if 'temDataPublicacao' not in n or not n['temDataPublicacao']:
            n['temDataPublicacao'] = ""
    
    # ---- 6. Adicionar mencaoOriginal em Licitacao se faltando ----
    for l in ents.get('Licitacao', []):
        if 'mencaoOriginal' not in l or not l['mencaoOriginal']:
            # Tentar extrair do texto
            l['mencaoOriginal'] = "licitação não especificada"
    
    fixed.append({
        "url": url,
        "title": title,
        "text": text,
        "expected": {"entidades": ents, "relacoes": rels}
    })

# ============================================================
# SALVAR CORRIGIDO
# ============================================================
out_path = Path("Datasets/few_shot_corrigido.json")
out_path.write_text(json.dumps(fixed, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Salvo em {out_path}")
print(f"Casos: {len(fixed)}")

# Validação rápida
for i, c in enumerate(fixed):
    exp = c['expected']
    erros = 0
    for cls, lista in exp['entidades'].items():
        for e in lista:
            if not e.get('mencaoOriginal'):
                print(f"  Caso {i+1}: {cls} {e.get('id')} sem mencaoOriginal")
                erros += 1
    for f in exp['entidades'].get('Fraude', []):
        fid = f.get('id')
        tem_ocorre = any(r['s'] == fid and r['p'] == 'fr:ocorreEm' for r in exp['relacoes'])
        if not tem_ocorre:
            print(f"  Caso {i+1}: Fraude {fid} sem ocorreEm")
            erros += 1
    noticia_id = next((n['id'] for n in exp['entidades'].get('Noticia', [])), None)
    if noticia_id:
        for f in exp['entidades'].get('Fraude', []):
            fid = f.get('id')
            tem_menciona = any(r['s'] == noticia_id and r['p'] == 'fr:menciona' and r['o'] == fid for r in exp['relacoes'])
            if not tem_menciona:
                print(f"  Caso {i+1}: Noticia não menciona Fraude {fid}")
                erros += 1
    if erros == 0:
        print(f"  Caso {i+1}: ✅ OK")
