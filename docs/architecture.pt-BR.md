# Arquitetura

[In English](architecture.md) · [Voltar à página inicial](../README.pt-BR.md)

## As partes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/parts-pt-dark.svg">
  <img src="figures/parts-pt-light.svg" alt="Agentes em Python, clientes MCP, outros programas e pessoas chegam ao mesmo motor pelo SDK, pelo servidor MCP, pelo gateway HTTP ou pelo terminal. O motor verifica, liga, busca e confere, e guarda notas Markdown, um registro SQLite e um índice de busca no disco local.">
</picture>

Existe um motor só e várias portas de entrada. O SDK roda dentro do seu processo Python. O servidor MCP, o gateway HTTP e o terminal são camadas finas sobre as mesmas funções, então uma regra aplicada num lugar vale em todos. Nenhuma parte precisa de modelo de linguagem.

## O que é guardado

Cada registro é um arquivo Markdown com um cabeçalho curto, e cada registro tem um número de revisão.

| Pasta | Guarda |
| :--- | :--- |
| `30_Fontes` | **Fontes**: cotações, atas, contratos, documentos |
| `10_Entidades` | Pessoas, projetos, conceitos |
| `20_Afirmacoes` | **Afirmações**: quem disse o quê, com a citação exata |
| `50_Sinteses` | **Conclusões** tiradas de outros registros |
| `40_Avaliacoes`, `60_Questoes`, `70_Operacao` | Questionários e notas, perguntas em aberto, procedimentos |

Tudo o que não é fonte precisa citar os registros em que se apoia, e a citação inclui a revisão: `{"record_id": "…", "revision": 1}`. O resto desta página decorre desse número.

## Quando uma fonte muda

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/cascade-pt-dark.svg">
  <img src="figures/cascade-pt-light.svg" alt="A cotação do fornecedor muda de 225.000 para 261.000 dólares. As duas conclusões que dependiam dela aparecem riscadas, e a busca passa a devolver só a cotação.">
</picture>

1. A fonte passa para a revisão 2. A revisão 1 fica no histórico.
2. A primeira conclusão cita a revisão 1, que não é mais a atual, e fica suspensa.
3. A segunda conclusão cita a primeira e também fica suspensa, e assim por diante.

Os registros suspensos continuam no disco e podem ser lidos pelo ID. Eles só saem da busca. Para trazer um de volta, alguém grava uma nova revisão citando a fonte atual.

Nada é marcado no banco quando isso acontece. A suspensão é calculada a cada vez, a partir das citações, por [`Knowledge.stale`](../src/conhecimento.py), e por isso não tem como ficar desencontrada das fontes.

## Gravação e leitura

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/paths-pt-dark.svg">
  <img src="figures/paths-pt-light.svg" alt="A gravação vai do agente às verificações, à mudança proposta no SQLite, à nota Markdown travada e à mudança confirmada no SQLite. A leitura vai das notas à conferência de integridade, à de validade, à busca e de volta ao agente.">
</picture>

Uma mudança existe em dois lugares, na nota e no registro SQLite, e nenhum sistema de arquivos atualiza os dois de uma vez. Por isso o registro anota primeiro o que vai acontecer, depois a nota é gravada com trava exclusiva e só então a mudança é confirmada.

Cada gravação leva uma chave escolhida por quem chama. É ela que permite recuperar uma gravação interrompida:

| O processo cai | O que se vê | O que fazer |
| :--- | :--- | :--- |
| antes de a mudança ser proposta | nada aconteceu | gravar de novo |
| depois da proposta, antes de a nota ser gravada | a versão anterior continua em uso | repetir a gravação com a mesma chave |
| depois de gravar a nota, antes de confirmar | nota nova ainda não aparece; em correção, a leitura para | repetir a gravação com a mesma chave |
| com a nota gravada pela metade, como numa queda de energia | o mesmo, e a repetição é recusada | devolver a versão anterior, de `estado/revisoes/` (ou apagar o arquivo novo), e repetir |

A leitura para nos dois últimos casos de propósito. O motor não sabe qual versão está certa até a gravação terminar e prefere não responder a responder com dúvida.

Repetir uma chave já confirmada devolve o resultado original, mesmo depois de outras mudanças. O que vale agora vem separado, em `current_state`.

## As verificações

- **Quem disse.** [`atribuicao.py`](../src/atribuicao.py) compara a citação com a fonte e com as pessoas conhecidas, seus apelidos e pronomes. Se a frase é de outra pessoa, ou se não dá para saber, a gravação é recusada.
- **O número está certo.** [`verificador_evidencias.py`](../src/verificador_evidencias.py) refaz um campo, uma soma de inteiros ou uma cadeia de dependência a partir da fonte citada. O resultado é um comprovante preso às revisões exatas, que vence com elas.
- **O arquivo foi mexido.** Cada nota é comparada com o hash do que o motor gravou. Uma nota editada ou ausente sai dos resultados, junto com o que depende dela, até alguém aceitar a edição ou restaurar o original com `emc reconciliar-edicao`.

## Busca

Três listas são combinadas por posição (*reciprocal rank fusion*): texto, ligações entre registros e, se o modelo estiver instalado, vetores do E5 multilíngue rodando no processador. Registros suspensos ou editados saem antes de qualquer resposta, e ela informa quantos ficaram de fora. O índice é só um atalho: apague `estado/recuperacao.sqlite3` e ele é refeito a partir das notas.

## Quem pode o quê

- As pastas precisam ser autorizadas antes de o motor criar ou abrir algo nelas.
- Os servidores só escutam neste computador, conferem o cabeçalho `Host` e limitam o tamanho e o ritmo dos pedidos.
- A página do gateway recebe um token que só lê. Para gravar é preciso o token do operador, que nunca é impresso.
- Nenhuma ferramenta MCP aceita uma nota editada à mão. A lista de ferramentas do SDK e o servidor MCP em inglês também não permitem marcar um registro como revisado por uma pessoa. Essas decisões são da pessoa.

## Onde procurar no código

| Assunto | Arquivos em [`src/`](../src/) |
| :--- | :--- |
| Fontes, travas, registro | `nucleo.py`, `documentos.py`, `exclusao.py`, `reconciliacao.py` (notas editadas) |
| Registros, ligações, validade | `conhecimento.py`, `esquemas.py` (formatos), `revalidacao.py`, `revisoes.py` (revisão humana), `avaliacoes.py` (notas) |
| Verificações | `atribuicao.py` (quem disse), `verificador_evidencias.py` e `evidencias.py` (comprovantes) |
| Busca | `recuperacao.py` |
| Portas de entrada | `ponte_pessoal.py` (MCP), `cli.py`, `dashboard.py` e a pasta [`apps/`](../apps/) |
| Trabalho em segundo plano | `autonomia.py` (fila), `supervisor.py`, `recuperacao_fila.py`, `coordenador.py`, `execucao.py` |
| Extras | `apoio_decisao.py` (decisões), `pesquisa.py` (consulta bibliográfica), `provedores.py` (modelos opcionais), `melhorias.py` (testa os próprios ajustes antes de adotar) |
| Pacote e testes | `recursos_pacote.py`, `autoteste.py` |

A especificação completa tem [17 capítulos](../00_Manual/indice-manual-cerebro.md), e o motor confere o hash deles ao iniciar. Há também guias mais antigos sobre [execução](guias/EXECUCAO.md), [autonomia](guias/AUTONOMIA.md) e [execução integrada](guias/EXECUCAO-INTEGRADA.md).
