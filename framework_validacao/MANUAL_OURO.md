# Manual de anotação do ouro (humano) — v1

> **Autoridade**: este manual normatiza como o ouro (gold standard) é produzido neste repositório.
> **Quando se aplica**: Fase 4+ (modo **KG (extractor)** na aba Grafo).
> **Escopo deste arquivo**: protocolo para quem **valida** a extração — o que marcar, o que não fazer, e o critério de decisão. Estudos de caso específicos ficam fora daqui.
> **Última atualização**: 2026-11-26.

---

## 1. O que você está criando

O **ouro** é o conjunto de **decisões humanas sobre a extração do modelo**, elemento por elemento.
Não é um conjunto de cópias nem de texto reescrito — é a sua avaliação, laudo a laudo, do que o LLM extraiu de cada notícia.

Depois do ouro fechado, o trabalho calcula sobre ele (com a sua anotação como referência):
o que o modelo acertou, o que inventou e o que omitiu — separado por tipo de nó e de aresta
(P/R/F1, micro/macro). As métricas só consomem documentos com `done=true`.

## 2. O que a validação NÃO é

- Não é reescrever a notícia nem "corrigir no texto".
- Não é clicar aleatoriamente para "passar logo" — cada clique é um laudo e alimentará as métricas de validação.
- Não é revisar a ontologia `fr:` nem o `shapes.ttl` — a ontologia está **fixa** e as decisões de escopo estão registradas em `PLAN.md` (§5, decisão 23) e em `HISTORICO.md`.

## 3. O que você pode fazer em cada elemento

Quatro ações, nenhuma outra:

| Ação | Significado | Consequência na métrica | Quando usar |
|---|---|---|---|
| **✓ correta** | O modelo extraiu certo: o elemento existe no texto e a classe/relação está certa | Verdadeiro positivo | Narrativa fiel (padrao esperado) |
| **✗ incorreta** | O modelo errou (inventou, atribuiu classe/tipo/relação errada, identidade reinventada) | Falso positivo | Erro de inclusão do modelo |
| **FN (➕)** | O modelo omitiu algo que deveria ter extraído; você adiciona o elemento | Falso negativo do modelo | Erro de omissão do modelo |
| **Override** (selects/campos do card) | O elemento existe mas um campo está errado (`tipoFraude`, `cargo`, `statusPessoa`, `trechoOrigem`, `tipoRelacao`) | Correção registrada no ouro (não vira FN/FP; entra no registro de anotação) | O elemento é o certo, o atributo não |

Regras práticas das ações:

- **Nós e arestas vindos do modelo (origem LLM)** recebem ✓/✗.
- **Nós e arestas adicionados por você (FN)** contam como FN — podem ser excluídos depois do card (✕ excluir).
- **Overrides** não eliminam o elemento nem valem como veredicto; corrigindo o valor, a anotação carrega o valor corrigido.
- Marcar incorreta e ainda corrigir via override no mesmo elemento é permitido e útil (registra o erro do modelo **e** a versão correta).
- `menciona`/`relataFraude` automáticas não entram na métrica; marcar ✓/✗ nelas é opcional.

## 4. Passo a passo mecânico

1. Abra `localhost:5000` → aba **Grafo** → confirme o toggle no modo **KG (extractor)** (primeiro botão; persistido em `localStorage.grafoModo`).
   - **O doc não é fraude empresarial?** Marque-o com o botão **"Excluir — não é fraude empresarial"** (rodapé, reversível, vale para qualquer modo) — ele sai do ouro, das métricas e de qualquer re-extração futura.
2. Navegue pelos documentos: botões `←`/`→`, `Ctrl+←` / `Ctrl+→`, filtro no seletor, atalho `p` (próximo pendente) ou `Ctrl+Enter` (concluir o atual e ir ao próximo pendente).
3. Comece pelo texto: **leia o texto** (painel abaixo do canvas) uma vez, sem pressa.
4. Percorra os **nós** (clique neles): para cada um, decida ✓/✗ ou corrija via campos do card.
5. Percorra as **arestas** (clique nas linhas): mesma decisão, uma a uma.
6. Procure o que falta: qualquer entidade/relação que o texto cita e o modelo não trouxe → **➕ FN** (nó ou aresta, com classe/predicado corretos).
7. Marque **concluído** (checkbox ou `Ctrl+Enter`) — o documento entra no conjunto `done=true`.
8. **`nomeNormalizado` é automático**: o formulário FN e o servidor aplicam a regra `[A-Z0-9_]` (MAIÚSCULAS, sem acento, `_` no lugar de espaços/pontuação) na criação do nó e em todo salvamento. Não é preciso digitar nem corrigir à mão. Verificação em lote: `python3 validacao/nome_norm.py --check` (relatório) / `--apply` (corrige, com backup).

Posição, seleção e veredictos **persistem entre reloads** (F5 preserva posição; autosave em `localStorage.grafoModo`, `anotacoes_kg_val.json` é a fonte de verdade).

Atalhos úteis (aba Grafo): `c` = ✓ correta, `x` = ✗ incorreta (antes era `i`), `p` = próximo pendente, `Ctrl+Enter` = concluir, `Ctrl+←/→` = navegar, `Ctrl+C` = copiar trecho.

Para lotes: o botão **✓ todos visíveis** marca como corretos apenas os elementos visíveis **ainda sem veredito**; arestas estruturais `menciona`/`relataFraude` são ignoradas. A confirmação mostra a quantidade e o botão **↶ desfazer lote** reverte o lote uma vez, desde que você não tenha trocado de documento (a troca limpa o desfazer, mas os vereditos já ficam salvos); itens que você mudou manualmente depois do lote não são revertidos. Use só depois de conferir que todos os elementos são realmente ✓; `c`/`x` continuam valendo um por um.

## 5. O critério de decisão (3 perguntas, nesta ordem)

Para **cada** elemento do grafo:

1. **Isso está escrito no texto?**
   - Sim → vá para a pergunta 2.
   - Não → **✗ incorreta** (o modelo inventou) *ou*, se for um elemento que o modelo omitiu, **FN** em vez de veredicto incorreta na não-existência.
2. **A classe/predicado está certo?**
   - Não → **✗ incorreta** (ou override se só o valor estivesse errado).
   - Ex.: pessoa que age/é autora não pode virar `fr:Empresa`; `Municipio` não é `Empresa`; MPs/TCs/polícias são `OrgaoPublico` e não vão para EMPRESA.
3. **Os dados vêm certos?**
   - `trechoOrigem` da `Fraude` é **literal e não vazio** (exatamente um por `Fraude`)?
   - `nomeNormalizado` em MAIÚSCULAS sem acento/underscores?
   - `statusPessoa` coerente com o que o texto afirma (nunca inventar condenação/absolvição)?
   - Valores da `Licitacao` (`numeroEdital`, modalidade, ano) conferidos com o texto?
   - Não → **override** (valor errado) ou **✗ incorreta** (inutilizável como extraído).

Regras de bolso de escopo (derivadas da reunião de 13/11 — detalhes e justificativas em `HISTORICO.md`/`PLAN.md`):

- **Envolvidos na fraude ficam**: autores, partícipes, beneficiários, intermediários (laranjas, operadores), familiares/sócios citados como parte do esquema.
- **Órgão lesado ou instrumento fica** (ex.: autarquia de abastecimento vítima de fraude).
- **Empresa pública / economia mista conta como `fr:Empresa`** (decisão do anotador, 19/11/2026): Casan, Celesc e afins são passíveis de fraude no domínio do trabalho (instituições, entes, pessoas e relações) — **não** marcar ✗ só por serem públicas. O prompt ainda diz "empresas só privadas"; essa regra será reescrita na próxima re-extração (`PLAN.md` §8 item 10a). Até lá, o anotador aceita essas empresas como corretas.
- **Afastados por suspeita de interferência política no curso do caso entram** (decisão do anotador, 19/11/2026, doc 763 — Beatriz Ribas/Akira Sato): não são periferia no sentido de "só investigam/denunciam"; foram removidos **por causa da irregularidade** (interferência nos inquéritos), logo o anotador os considera relacionados ao evento. Distinto de quem apenas denuncia/investiga sem vínculo com a irregularidade (ex.: deputado Ivan Naatz, que fica fora).
- **Periferia institucional sai**: quem só atende, investiga, processa, julga, denuncia, informa ou divulga (`Polícia`, `MP`, `TCE/TCU/CGU`, `juiz/tribunais`, `denunciantes`, `advogados`, `jornalistas`).
- **Porta-vozes e comentaristas institucionais saem**: quem só **comenta, explica ou informa** em nome de órgão (assessoria, diretoria, comunicação institucional) ou em nome próprio após o fato ("diz que", "afirma", "em entrevista", "segundo o/a…") é periferia institucional → **✗ incorreta**; se quiser, registre o porquê na nota do documento.
- **Checkbox "ocultar menciona/relataFraude estruturais" — deixe marcado.** As arestas `Noticia → menciona` e `Noticia → relataFraude` são geradas automaticamente pelo modelo (padrão few-shot) e **não entram na métrica** (ver `PLAN.md` §4, Fase 5); validar essas arestas não acrescenta informação ao ouro. Julgamento de verdade é sobre nós e relações semânticas.

Quando um caso não couber em nenhuma regra, **registre a sua decisão e o porquê em `nota` do documento** — é o material das próximas iterações do ouro.

## 6. Veredictos × overrides × métricas — régua do ouro (DECISÃO ABERTA)

**O que o código faz (verificado em `metricas_kg.py`/`app.py`):**

- TP/FP/FN contam **só por veredicto** (`correct`⇒TP; `incorrect`⇒FP; element FN⇒FN). O conteúdo do campo override (label, tipoFraude, statusPessoa, cargo, tipoRelacao, nomeNormalizado, trechoOrigem) nunca entra na contagem.
- Elementos são identificados por ID (`n:xxx:…`), não pelo texto exibido — renomear o label não altera como o elemento é contabilizado; serve para o ouro refletir a forma correta de leitura.
- Overrides existem para o ouro guardar a forma corrigida; não para "conceder nota ao modelo".
- As arestas estruturais `fr:menciona`/`fr:relataFraude` não entram em nenhuma métrica.

**Decisão tomada em 2026-11-26 (usuário): Régua A — estrita.** Qualquer override substantivo ⇒ **✗ incorreta**. O modelo **não recebe crédito por reparo humano** — quem acertou foi o anotador.

Alternativas consideradas (registro histórico):

- **Régua A — estrita**: qualquer override substantivo ⇒ ✗ incorreta. **ADOTADA.**
- **Régua B — assistida**: override tolerado ⇒ ✓ correta (mediria aceitação após correção mínima). **Não adotada.**
- **Misto A/B**: cosméticos ⇒ ✓; semânticos ⇒ ✗. **Não adotada** (a normalização automática de `nomeNormalizado` já não conta como reparo humano).

As métricas continuam lendo `anotacoes_kg_val.json`; a decisão A é aplicada no momento da anotação, não por um filtro posterior no código.

### Contexto do objetivo final (decisões complementares, 2026-11-26)

A mesma anotação alimenta **dois produtos com propósitos diferentes**, agora com regra definida para cada um:

1. **Métricas limpas da extração do modelo** — P/R/F1 por tipo de tripla e comparação entre extratores. Vale a **Régua A**: o modelo não leva ponto pela correção feita pelo humano.
2. **Triplas ouro validadas por humano** — grafo RDF para publicação do dataset e etapas futuras (linkage/cross-referencing de entidades, expansão de relações, consultas SPARQL e reuso como gold). Vale a decisão: **a versão corrigida pelo humano é a que o Turtle afirma**.

> **In one sentence: the model gets no credit for human repairs, but the published gold graph should contain the repaired truth.**

**Composição do `grafo_ouro.ttl` (implementada no exportador):**

- entram **✓**, **FNs** e a **versão corrigida** de itens marcados ✗ que possuem `override`;
- não entram **✗ puros** (sem correção) nem arestas com ponta removida;
- não entram documentos excluídos;
- `fr:menciona` / `fr:relataFraude` continuam fora das métricas; se aparecerem no Turtle, são carga estrutural, não relação semântica avaliada.

Isso não altera as métricas nem as anotações — só define o que o RDF publicado afirma.

## 7. Fechamento obrigatório — exportar o ouro em RDF/Turtle

A validação **só está fechada** quando, além de todos os documentos do escopo estarem `done=true` ou excluídos, o grafo validado for exportado em Turtle. Esse arquivo é o **gold standard de triplas anotadas por humano**, derivado da saída do extrator KG — não é texto reescrito e não é uma nova extração.

### Procedimento

1. Confirme o modo **KG (extractor)** na aba Grafo (botão KG ativo; não use o modo Flat para o ouro).
2. Confira que não restam documentos pendentes: barra em `N/N`, com excluídos fora do ouro.
3. Clique em **↓ Turtle** no painel direito (o botão usa `/api/grafo/export?modo=kg`) **ou** rode:

```bash
python3 scripts/grafo_export_turtle.py \
  --base validacao/grafo_base_kg.json \
  --anot validacao/anotacoes_kg_val.json \
  --out validacao/grafo_ouro.ttl \
  --shacl
```

> ⚠️ Os defaults do script são os arquivos **flat**. Para o ouro KG, passe `--base` e `--anot` explicitamente como acima.

4. Confira o relatório no stdout: `docs_exportados`, `triples`, `fn_nodes`, `fn_edges`, `docs_excluidos`. O `rdflib` já valida a sintaxe; com `--shacl`, o resultado esperado é `CONFORMS: True`.

### O que o Turtle-final representa

- Triplas **validadas pelo anotador**: ✓, FNs adicionadas e overrides aplicados (`cargo`, `tipoFraude`, `statusPessoa`, `mencaoOriginal`, `nomeNormalizado`, `trechoOrigem`, `tipoRelacao`). O campo `label` é de exibição na UI; o que vai para o RDF é a forma corrigida nesses campos semânticos.
- IRIs estáveis (`iri:` / `tri:`), então o arquivo sobrevive a regenerações do base.
- Documentos excluídos não entram.
- As arestas estruturais `fr:menciona` / `fr:relataFraude` continuam fora das métricas (§6); se aparecerem no Turtle, são carga estrutural, não relação semântica avaliada.

**Regra aplicada (2026-11-26):** o exportador descarta ✗ puros e mantém a versão corrigida de ✗ com override, conforme §6. Exemplos já conferidos: FRBL e `e:752:4` saem; Rodrigo Cesari/doc `793` sai; a Fraude corrigida do doc `249` entra com `mencaoOriginal`/`nomeNormalizado` corrigidos. As métricas não dependem desse filtro — leem `anotacoes_kg_val.json`.

**Tarefa aberta opcional (não bloqueia o fechamento):** emitir `rdfs:label` no `grafo_ouro.ttl`, para que o rótulo legível corrigido pelo humano também apareça como tripla. Hoje o exportador não emite `label`; ele grava apenas os campos semânticos corrigidos listados acima. A decisão A e o filtro do ouro **não dependem** dessa melhoria. Se adotada, implementar no laço de nós de `scripts/grafo_export_turtle.py`, com teste e regeneração do Turtle; não altera métricas nem anotações.

---

*Fim do manual v1.4 (2026-11-26). Se um modo de falha novo for recorrente e você corrigir ≥3 vezes, reportar como necessidade de ajuste (prompt/pós-processador/ontologia) em vez de repassá-lo no ouro caso a caso.*
