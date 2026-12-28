# Dossiê de decisão

[In English](README.md) · [Voltar ao projeto](../../README.pt-BR.md)

Um aplicativo local pequeno, feito sobre o motor. Ele carrega uma decisão com as fontes dela, deixa você mudar uma premissa e mostra quais conclusões, notas e comprovantes deixam de valer.

```bash
python apps/dossie_studio/cli.py --workspace ./testes_temporarios/dossie serve --preload engenharia_cotacao
```

Abra http://127.0.0.1:8090 e aperte **Mudar a premissa deste caso**.

| Caso | O que contém | A premissa que muda |
| :--- | :--- | :--- |
| `engenharia_cotacao` | cotação de um cluster de GPU, ata de reunião e parecer técnico | o fornecedor sobe o preço e reduz o nível de serviço |
| `juridico_contrato` | contrato, aditivo e parecer jurídico | um segundo aditivo muda o aviso prévio de 30 para 90 dias |
| `pesquisa_decisao` | questionário, nota e um experimento | uma resposta é corrigida |

Os mesmos passos funcionam no terminal: `scenarios`, `load <caso>`, `mutate <caso>`, `status` e `search <texto>`.

Todos os dados são fictícios.
