# Epistemic Memory Core

[![testes](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml/badge.svg)](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml)

Memória para agentes de IA que retira uma conclusão quando a fonte por trás dela muda.

[Read in English](README.md)

Um agente lê uma cotação, conclui que a compra cabe no orçamento e guarda as duas coisas. Uma semana depois o fornecedor aumenta o preço. Em muitas memórias de agente, a cotação é atualizada e a conclusão antiga continua lá, pronta para ser usada como se ainda valesse.

Aqui, toda conclusão registra de qual revisão de qual fonte ela saiu. Quando a fonte muda, tudo o que se apoia na revisão antiga sai da busca, direto ou por meio de outras conclusões.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/cascade-pt-dark.svg">
  <img src="docs/figures/cascade-pt-light.svg" alt="A cotação do fornecedor muda de 225.000 para 261.000 dólares. As duas conclusões que dependiam dela aparecem riscadas, e a busca passa a devolver só a cotação.">
</picture>

## Experimente

Sem chave de API, sem baixar modelo e sem instalar nada além do Python 3.11 ou 3.12.

```bash
git clone https://github.com/leoguimaraes49/epistemic-memory-core.git
cd epistemic-memory-core
python examples/quickstart.py
```

```text
Recalled before the price change:
   Approve the vendor
   Vendor quote
   Cluster fits the budget
Recalled after:
   Vendor quote
```

O exemplo inteiro tem [60 linhas de Python](examples/quickstart.py).

## Funciona? E quanto custa?

[`benchmarks/staleness_eval.py`](benchmarks/staleness_eval.py) monta 100 grafos aleatórios de fontes e conclusões, edita uma fonte em cada um e conta o que o agente ainda receberia. São três estratégias: trocar o texto da fonte (*upsert*), retirar também as conclusões cuja referência direta mudou (*conferir versão*) e este motor.

| | upsert | conferir versão | motor |
| :--- | ---: | ---: | ---: |
| Conclusões vencidas ainda entregues | 335 de 335 | 262 de 335 | **0 de 335** |
| Conclusões válidas retiradas após corrigir um erro de digitação | **0 de 336** | 78 de 336 | 336 de 336 |

A segunda linha é o preço. O motor segue referências e não lê significado, então corrigir uma letra na fonte também suspende tudo o que foi construído sobre ela, até alguém confirmar de novo. Isso serve para orçamento, contrato e pesquisa, em que errar custa mais do que olhar duas vezes. Não serve para histórico de conversa.

O resultado não depende de um algoritmo exclusivo daqui: qualquer sistema que siga as referências até o fim chegaria ao mesmo zero. O que o motor acrescenta é fazer isso por padrão, em armazenamento durável, com cerca de 7 ms por gravação e 3 ms por busca num grafo pequeno.

Há também uma [lista de 28 verificações de comportamento](benchmarks/RESULTS.md), com o tempo de cada operação.

## Como funciona

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/paths-pt-dark.svg">
  <img src="docs/figures/paths-pt-light.svg" alt="A gravação vai do agente às verificações, à mudança proposta no SQLite, à nota Markdown travada e à mudança confirmada no SQLite. A leitura vai das notas à conferência de integridade, à de validade, à busca e de volta ao agente.">
</picture>

- **As notas são Markdown comum e o SQLite é o livro de registro.** Dá para abrir, comparar e copiar a memória com qualquer ferramenta. O SQLite guarda o que foi proposto e o que foi confirmado; se o processo cair no meio, a gravação fica pendente e a nota, bloqueada, até a mesma gravação ser repetida e terminar.
- **A validade é calculada na leitura.** Nenhuma tarefa precisa rodar antes de uma conclusão vencida sumir. [`Knowledge.stale`](src/conhecimento.py) compara a revisão citada por cada registro com a atual e segue as ligações a partir daí.
- **Gravar de novo é seguro.** Cada gravação leva uma chave. Repetir a chave devolve o resultado original, sem gravar duas vezes.
- **A fala fica com quem falou.** A frase de uma pessoa não pode ser guardada como declaração de outra. São [regras](src/atribuicao.py), não um modelo, e elas recusam o que não conseguem resolver.
- **Números podem ser conferidos sem modelo.** [Um verificador pequeno](src/verificador_evidencias.py) confere campos, somas e cadeias de dependência na fonte citada e emite um comprovante, que vence quando a fonte muda.
- **Nota editada por fora fica separada.** O hash deixa de bater, e saem dos resultados aquela nota e o que depende dela. O resto continua funcionando.

A busca combina texto, ligações entre registros e, se você baixar o modelo, vetores locais (E5 multilíngue no ONNX Runtime). Detalhes no [guia de arquitetura](docs/guias/ARQUITETURA.md).

## Use no seu agente

**Python**

```python
from apps.agent_memory_sdk import EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/agent")
quote = memory.remember_source("Cotação", "Cluster de GPU, primeiro ano: 225.000 dólares.")
memory.recall_context("custo do cluster")
```

O [SDK](apps/agent_memory_sdk/README.md) traz também uma proteção que fica entre o modelo e o usuário, confere cada resposta com a memória e tenta de novo quando uma fonte mudou no meio da conversa. Para ver sem internet: `python examples/grok_epistemic_agent.py --offline-demo`.

**MCP.** `emc-mcp` oferece 33 ferramentas em português e `emc-mcp-en`, 13 em inglês, para o Claude ou outro cliente MCP. [Como ligar](docs/setup.md#mcp).

**HTTP.** `emc-gateway` abre uma API JSON local e uma página que desenha qual registro depende de qual. [Como ligar](docs/setup.md#http-gateway).

## Limites

- Ele sabe o que uma conclusão cita, não se ela estava certa desde o início.
- Se o agente guardar a conclusão com a fonte errada, a cascata também sai errada.
- Uma máquina, um gravador por vez. Os servidores HTTP só escutam em localhost.
- As notas não são criptografadas. Use criptografia de disco se o conteúdo pedir.

## Testes

29 suítes rodam em Linux, macOS e Windows a cada envio. Elas derrubam o processo no meio da gravação, corrompem arquivos e vetores, colocam leitores e gravadores para disputar e alimentam o leitor com texto hostil.

```bash
pip install -r requirements-execucao04.txt
CEREBRO_PESSOAL_ACESSO=permitido python src/cli.py autotestes
```

## Mais

- [Instalação e configuração](docs/setup.md) (em inglês)
- [Arquitetura](docs/guias/ARQUITETURA.md) e a [especificação em 17 capítulos](00_Manual/indice-manual-cerebro.md)
- [Histórico de versões](CHANGELOG.md), [segurança](SECURITY.md), [privacidade](PRIVACY.md)

Licença MIT. Feito por [Leonardo Guimarães](https://github.com/leoguimaraes49). Listado no [M8ven](https://m8ven.ai/mcp/leoguimaraes49-epistemic-memory-core-19kbfa?s=readme).
