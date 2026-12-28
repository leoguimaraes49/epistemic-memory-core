# SDK em Python

[In English](README.md) · [Voltar ao projeto](../../README.pt-BR.md)

Use a memória no seu próprio processo Python, entregue-a a um modelo como ferramentas ou confira as respostas de um modelo com ela.

## Guardar, citar, corrigir

```python
from apps.agent_memory_sdk import EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/agent")

quote = memory.remember_source("Cotação do cluster", '{"setup": 45000, "yearly": 180000}', source_kind="document")
memory.synthesize(
    "O cluster cabe no orçamento",
    content="O primeiro ano custa 225.000 dólares.", scope="Orçamento 2027",
    basis_refs=[{"record_id": quote["id"], "revision": 1}], limitations=["Só o primeiro ano."],
)

memory.recall_context("cluster orçamento")   # devolve os dois
memory.rectify_source(quote["id"], 1, '{"setup": 45000, "yearly": 216000}', "Preço novo")
memory.recall_context("cluster orçamento")   # devolve só a cotação
memory.blast_radius(quote["id"])             # o que foi suspenso e por quê
```

Toda gravação aceita uma `operation_key`. Se a chamada pode ter falhado no meio, repita com a mesma chave: ela termina a gravação interrompida ou devolve o resultado original, se já tinha dado certo.

Pastas fora de `testes_temporarios/` precisam ser autorizadas antes. Veja [Pastas de trabalho](../../docs/setup.pt-BR.md#pastas-de-trabalho).

## Conferir um número

```python
receipt = memory.verify_claims([{
    "id": "primeiro_ano", "kind": "sum", "value": 261000,
    "refs": [{"record_id": quote["id"], "revision": 2, "path": "/setup"},
             {"record_id": quote["id"], "revision": 2, "path": "/yearly"}],
}])
receipt["status"]                            # "verified", ou "rejected" se a soma estiver errada
```

Há três tipos de alegação: `field` (um valor), `sum` (números inteiros) e `chain` (A exige B, B exige C). Nenhum modelo participa. O comprovante passa a `stale` quando a fonte muda.

## Registrar quem disse o quê

`assert_fact()` guarda uma afirmação com a citação exata e a pessoa a quem ela pertence. Se a frase na fonte é de outra pessoa, levanta `AttributionError` e não guarda nada.

## Entregar a um modelo como ferramentas

```python
tools = memory.as_openai_tools()             # formato da OpenAI e da xAI
declarations = memory.as_gemini_declarations()

memory.dispatch_tool_call("recall_context", '{"query": "teto anual", "limit": 5}')
# {"ok": True, "status": "ok", "tool": "recall_context", "error_code": None, "result": {...}}
```

O modelo enxerga 11 ferramentas. Marcar um registro como revisado por uma pessoa não é uma delas.

Quando uma chamada falha, `error_code` diz o motivo:

| Código | Significado |
| :--- | :--- |
| `ACCESS_DENIED` | falta `CEREBRO_PESSOAL_ACESSO=permitido`, ou o cofre está em manutenção |
| `UNKNOWN_TOOL` | a ferramenta não existe ou não é aberta a modelos |
| `MALFORMED_ARGUMENTS` | JSON inválido, tipo errado ou campo desconhecido |
| `ATTRIBUTION_FIREWALL_BLOCKED` | a frase é de outra pessoa, ou não está claro de quem é |
| `REVISION_CONFLICT` | a revisão citada não é a atual, ou a chave já serviu a outro pedido |
| `RESOURCE_LOCKED` | o arquivo está ocupado; tente de novo |
| `UNCERTAIN_EFFECT` | uma gravação anterior foi interrompida e precisa ser resolvida antes |
| `VALIDATION_ERROR` | o registro quebra uma regra |
| `IO_STORAGE_ERROR` | falha do disco ou do SQLite |

## Conferir as respostas de um modelo

O `EpistemicAgentGuard` conduz a conversa com o modelo, confere cada resposta com a memória e só libera o que se sustenta. Se uma fonte mudou no meio, ele mostra a diferença ao modelo e pergunta de novo.

```bash
python examples/grok_epistemic_agent.py --offline-demo --export-html relatorio.html
```

Essa demonstração não usa chave nem internet: o modelo é simulado. [Como usar com um de verdade](../../docs/setup.pt-BR.md#conferir-as-respostas-de-um-modelo).

## Demonstração e testes

```bash
export CEREBRO_PESSOAL_ACESSO=permitido
python apps/agent_memory_sdk/cli_demo.py --workspace ./testes_temporarios/demo --cleanup
python tests/testes_agent_sdk.py
```

A demonstração passa trabalho entre três agentes simulados. `--cleanup` remove só a pasta que ela criou.
