# Decision dossier

[Em português](README.pt-BR.md) · [Back to the project](../../README.md)

A small local application built on the engine. It loads a decision with its sources, lets you change one premise, and shows which conclusions, scores and receipts stop holding. The page itself is in Portuguese.

```bash
python apps/dossie_studio/cli.py --workspace ./testes_temporarios/dossier serve --preload engenharia_cotacao
```

Open http://127.0.0.1:8090 and press **Mudar a premissa deste caso** ("Change this case's premise").

| Case | What it contains | The premise that changes |
| :--- | :--- | :--- |
| `engenharia_cotacao` | a GPU cluster quote, meeting minutes and a technical opinion | the vendor raises the price and lowers the service level |
| `juridico_contrato` | a contract, its amendment and a legal opinion | a second amendment moves the notice period from 30 to 90 days |
| `pesquisa_decisao` | a questionnaire, a score and an experiment | one answer is corrected |

The same steps work from the terminal: `scenarios`, `load <case>`, `mutate <case>`, `status` and `search <text>`.

All the data is fictional.
