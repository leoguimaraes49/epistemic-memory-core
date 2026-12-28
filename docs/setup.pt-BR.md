# Instalação e configuração

[In English](setup.md) · [Voltar à página inicial](../README.pt-BR.md)

Python 3.11 ou 3.12 em Linux, macOS ou Windows. No Windows, use `.venv\Scripts\python.exe` onde esta página diz `python`.

## Instalar

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-execucao04.txt
pip install --no-deps -e .        # sem o -e, instala normalmente, fora do clone
```

Isso cria os comandos `emc` (terminal), `emc-mcp`, `emc-mcp-en`, `emc-gateway`, `emc-dossie`, `emc-dashboard` e `emc-verifier`.

## Pastas de trabalho

O motor se recusa a criar ou abrir uma pasta que não foi autorizada, e confere isso antes de tocar no disco. As pastas dentro de `testes_temporarios/`, no clone, estão sempre liberadas. Para qualquer outro lugar, liste a pasta:

```bash
export EMC_AUTHORIZED_ROOTS="/srv/memoria"        # separe várias com ":" (";" no Windows)
export CEREBRO_PESSOAL_ACESSO=permitido           # permite que os servidores leiam e gravem conteúdo
```

`EMC_SYSTEM` e `EMC_VAULT` definem uma única pasta fixa, no lugar da lista.

Para começar um cofre que também abre no Obsidian:

```bash
python scripts/iniciar-template.py --destino ./meu-cofre --nome "Meu cofre"
python src/dashboard.py            # http://127.0.0.1:8080
```

## Vetores

São opcionais. Sem eles, a busca usa texto e ligações. Baixe os dois arquivos para `modelos/e5-multilingual-small/`, ou aponte `EMC_EMBEDDINGS_DIR` para outra pasta. O hash dos dois é conferido antes do uso.

- [model.onnx](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx) (470 MB)
- [tokenizer.json](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/tokenizer.json) (17 MB)

## MCP

```json
{
  "mcpServers": {
    "epistemic_memory": {
      "command": "emc-mcp",
      "env": {
        "CEREBRO_PESSOAL_ACESSO": "permitido",
        "EMC_SYSTEM": "/srv/memoria/sistema",
        "EMC_VAULT": "/srv/memoria/cofre"
      }
    }
  }
}
```

`emc-mcp` é o servidor completo, com 33 ferramentas em português. `emc-mcp-en` tem 13, em inglês, e recebe a pasta por `--workspace`, como mostra a [página em inglês](setup.md#mcp).

## Gateway HTTP

```bash
export CEREBRO_PESSOAL_ACESSO=permitido
export EMC_GATEWAY_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
emc-gateway --workspace ./testes_temporarios/gateway serve --port 8095 --seed-demo
```

Abra http://127.0.0.1:8095 para ver o mapa de registros. A página só lê. Para gravar, por ela ou por outro programa, é preciso o token:

```bash
curl -X POST http://127.0.0.1:8095/api/v1/sources \
  -H "Authorization: Bearer $EMC_GATEWAY_TOKEN" -H "Content-Type: application/json" \
  -d '{"operation_key": "cotacao-1", "title": "Cotação", "source_kind": "document", "content": "Cluster de GPU: 225.000 dólares"}'
```

O token nunca é impresso. Se você pedir uma porta e ela estiver ocupada, o gateway para com o código 75 em vez de trocar de porta. Todas as rotas estão na [página do gateway](../apps/http_gateway/README.pt-BR.md).

## Conferir as respostas de um modelo

```python
from apps.agent_memory_sdk import EpistemicAgentGuard, EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/guard")
guard = EpistemicAgentGuard(memory, model="grok-3", base_url="https://api.x.ai/v1")
result = guard.run("Devemos aprovar a cotação do cluster?")
result.status        # "verified", "verified_after_retry" ou "blocked"
```

Funciona com xAI, OpenAI ou um servidor de modelo na sua máquina. Outros endereços são recusados. Acrescente `--export-html relatorio.html` ao `examples/grok_epistemic_agent.py` para receber um relatório do que foi barrado e por quê.
