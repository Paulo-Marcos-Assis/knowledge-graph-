# knowledge-graph

Repositório para reprodutibilidade: dataset de ouro com 52 triplas rdf validadas; conjunto de teste com 70 triplas extraídas, ainda não validadas; ontologia; scripts e framework de validação.

Modelo LLM utilizado: `qwen3.8:27b`.

Conteúdo:

- `dados/ouro_52/` — **dataset ouro validado por humano** (`grafo_ouro.ttl`, base, anotacao, exclusoes, metricas52).
- `dados/segundo_conjunto_teste2_70_nao_validado/` — **segundo conjunto (70; NAO validado; aberto)**; `FRAUDE_EMPRESA`+`com_empresa_com_pessoa`; `ttl_ok` 70/70; 6.122 triplas.
- `ontologia/` — `fr_unificada.ttl` + `shapes.ttl`.
- `scripts/` — **todos os scripts**.
- `framework_validacao/` — **framework de validacao**; **validacao das triplas na aba KG (extractor)**.

