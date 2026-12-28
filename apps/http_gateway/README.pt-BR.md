# Gateway HTTP

[In English](README.md) · [Voltar ao projeto](../../README.pt-BR.md)

Uma API JSON local sobre a memória, para programas que não são escritos em Python, e uma página que desenha qual registro depende de qual. Usa só a biblioteca padrão do Python e só escuta neste computador.

[Como ligar](../../docs/setup.pt-BR.md#gateway-http). Para ver funcionando do começo ao fim, com limpeza no final:

```bash
CEREBRO_PESSOAL_ACESSO=permitido python apps/http_gateway/cli.py --workspace ./testes_temporarios/demo --cleanup demo
```

## Dois tokens

| Token | De onde vem | O que pode |
| :--- | :--- | :--- |
| Da página | criado cada vez que a página é aberta | só ler; qualquer gravação recebe `403 insufficient_scope` |
| Do operador | `EMC_GATEWAY_TOKEN`, escolhido por você e nunca impresso | ler e gravar |

Estar no mesmo computador não basta para gravar. Isso importa quando vários agentes dividem uma máquina. Na página, abra "Liberar escrita" e cole o token do operador; ele fica só na memória daquela aba.

## Rotas

Envie o token em cada pedido: `Authorization: Bearer <token>`.

| Rota | O que faz | Grava? |
| :--- | :--- | :--- |
| `GET /api/v1/health` | contagens, e se está tudo consistente | não |
| `GET /api/v1/graph` | todos os registros e ligações; use `?include_superseded=true` para as revisões antigas | não |
| `GET /api/v1/lineage/<id>` | de onde um registro veio e o que depende dele | não |
| `POST /api/v1/search` | busca; registros suspensos ficam de fora | não |
| `POST /api/v1/sources` | guarda uma fonte | sim |
| `POST /api/v1/sources/rectify` | corrige uma fonte e suspende o que dependia dela | sim |
| `POST /api/v1/knowledge` | guarda uma entidade, afirmação ou conclusão | sim |
| `POST /api/v1/verify-claims` | confere campos, somas e cadeias e emite um comprovante | sim |

## Uma correção, passo a passo

```bash
API=http://127.0.0.1:8095/api/v1
AUTH="Authorization: Bearer $EMC_GATEWAY_TOKEN"

# 1. Guarda a cotação. A resposta traz o record_id, dentro de rev_ref.
curl -X POST $API/sources -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "cotacao-1", "title": "Cotação do cluster", "source_kind": "document",
  "content": "{\"setup\": 45000, \"yearly\": 180000}"}'

# 2. Guarda uma conclusão que cita a revisão 1.
curl -X POST $API/knowledge -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "cabe-1", "record_type": "synthesis", "title": "O cluster cabe no orçamento",
  "payload": {"synthesis_kind": "knowledge_summary", "content": "O primeiro ano custa 225.000 dólares.",
              "scope": "Orçamento 2027", "limitations": ["Só o primeiro ano."], "as_of": "2026-12-28",
              "coverage_status": "supported_within_scope",
              "basis_refs": [{"record_id": "<record_id>", "revision": 1}]}}'

# 3. Corrige a cotação. A resposta lista a conclusão em newly_suspended_ids.
curl -X POST $API/sources/rectify -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "cotacao-2", "record_id": "<record_id>", "expected_revision": 1,
  "reason": "Preço novo", "content": "{\"setup\": 45000, \"yearly\": 216000}"}'
```

Repetir um pedido com a mesma `operation_key` nunca grava duas vezes. A resposta original volta com `"replayed": true`, e o que vale agora vem em `current_state`. Se a primeira tentativa foi interrompida, a repetição termina o serviço.

## Proteções

O gateway confere o cabeçalho `Host`, compara tokens em tempo constante, recusa corpos acima de 64 KB, limita o ritmo dos pedidos e envia uma política de conteúdo restrita. Se a porta pedida estiver ocupada, para com o código 75. Se o acesso não foi liberado, para com o código 64.
