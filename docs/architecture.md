# Architecture

[Em português](architecture.pt-BR.md) · [Back to the README](../README.md)

## The parts

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/parts-en-dark.svg">
  <img src="figures/parts-en-light.svg" alt="Python agents, MCP clients, other programs and people reach the same engine through the SDK, the MCP server, the HTTP gateway or the command line. The engine checks, links, searches and verifies, and keeps Markdown notes, a SQLite ledger and a search index on the local disk.">
</picture>

There is one engine and several ways in. The SDK runs inside your Python process. The MCP server, the HTTP gateway and the command line are thin layers over the same functions, so a rule enforced in one place is enforced in all of them. No part needs a language model.

## What is stored

Every record is a Markdown file with a small header, and every record has a revision number.

| Folder | Holds |
| :--- | :--- |
| `30_Fontes` | **Sources**: quotes, minutes, contracts, documents |
| `10_Entidades` | People, projects, concepts |
| `20_Afirmacoes` | **Statements**: who said what, with the exact quote |
| `50_Sinteses` | **Conclusions** drawn from other records |
| `40_Avaliacoes`, `60_Questoes`, `70_Operacao` | Questionnaires and scores, open questions, procedures |

Anything that is not a source must cite the records it rests on, and the citation includes the revision: `{"record_id": "…", "revision": 1}`. Everything else in this page follows from that number.

## When a source changes

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/cascade-en-dark.svg">
  <img src="figures/cascade-en-light.svg" alt="A vendor quote changes from 225,000 to 261,000 USD. The two conclusions that depended on it are struck out, and a search now returns only the quote.">
</picture>

1. The source gets revision 2. Revision 1 is kept in the history.
2. The first conclusion cites revision 1, which is no longer current, so it is suspended.
3. The second conclusion cites the first, so it is suspended too, and so on down the chain.

Suspended records are still on disk and can be read by ID. They only leave the search results. To bring one back, someone writes a new revision that cites the current source.

Nothing is marked in the database when this happens. Suspension is worked out each time from the citations, by [`Knowledge.stale`](../src/conhecimento.py), so it cannot fall out of step with the sources.

## Writing and reading

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/paths-en-dark.svg">
  <img src="figures/paths-en-light.svg" alt="Writing goes from the agent through checks, a proposed change in SQLite, a locked Markdown note, and a confirmed change in SQLite. Reading goes from the notes through an integrity check, a validity check and the search back to the agent.">
</picture>

A change exists in two places, the note and the ledger, and no file system can update both at once. So the ledger first records what is about to happen, then the note is written under an exclusive lock, and only then is the change confirmed.

Each write carries a key chosen by the caller. That key is what makes an interrupted write recoverable:

| The process dies | What you see | What to do |
| :--- | :--- | :--- |
| before the change is proposed | nothing happened | write again |
| after it is proposed, before the note is written | the previous version is still in use | repeat the write with the same key |
| after the note is written, before it is confirmed | a new note is not visible yet; for a correction, reading stops | repeat the write with the same key |
| with the note half written, as in a power cut | the same, and repeating is refused | put back the previous version from `estado/revisoes/` (or delete the new file), then repeat |

Reading stops in the last two cases on purpose. The engine does not know which version is right until the write finishes, and it prefers no answer to a doubtful one.

Repeating a key that was already confirmed returns the original result, even after later changes. What is true now comes separately, under `current_state`.

## The checks

- **Who said it.** [`atribuicao.py`](../src/atribuicao.py) compares the quote with the source and with the known people, their nicknames and pronouns. If the sentence belongs to someone else, or it cannot tell, the write is refused.
- **Is the figure right.** [`verificador_evidencias.py`](../src/verificador_evidencias.py) recomputes a field, a whole-number sum or a dependency chain from the cited source. The result is a receipt tied to the exact revisions, so it expires with them.
- **Was the file touched.** Each note is compared with the hash of what the engine wrote. An edited or missing note leaves the results, together with what depends on it, until someone accepts the edit or restores the original with `emc reconciliar-edicao`.

## Search

Three rankings are merged with reciprocal rank fusion: full text, links between records and, if the model is installed, vectors from multilingual E5 running on the CPU. Suspended and edited records are removed before anything is returned, and the response says how many were left out. The index is a cache: delete `estado/recuperacao.sqlite3` and it is built again from the notes.

## Who can do what

- Folders must be authorized before the engine creates or opens anything in them.
- The servers listen only on this computer, check the `Host` header and limit request size and rate.
- The gateway page gets a token that can only read. Writing takes the operator's token, which is never printed.
- No MCP tool can accept a note that was edited by hand. The SDK tool list and the English MCP server also leave out marking a record as reviewed by a person. Those decisions belong to the person.

## Where to look in the code

The file names are in Portuguese. This is what they do.

| Topic | Files in [`src/`](../src/) |
| :--- | :--- |
| Sources, locks, ledger | `nucleo.py`, `documentos.py`, `exclusao.py` (deletion), `reconciliacao.py` (edited notes) |
| Records, links, validity | `conhecimento.py`, `esquemas.py` (formats), `revalidacao.py`, `revisoes.py` (human review), `avaliacoes.py` (scores) |
| Checks | `atribuicao.py` (who said it), `verificador_evidencias.py` and `evidencias.py` (receipts) |
| Search | `recuperacao.py` |
| Ways in | `ponte_pessoal.py` (MCP), `cli.py`, `dashboard.py`, and the [`apps/`](../apps/) folder |
| Background work | `autonomia.py` (queue), `supervisor.py`, `recuperacao_fila.py`, `coordenador.py`, `execucao.py` |
| Extras | `apoio_decisao.py` (decisions), `pesquisa.py` (bibliographic lookup), `provedores.py` (optional models), `melhorias.py` (tests its own settings before adopting them) |
| Packaging and tests | `recursos_pacote.py`, `autoteste.py` |

The full specification has [17 chapters, in Portuguese](../00_Manual/indice-manual-cerebro.md). The engine checks their hashes when it starts, which is why they are not translated here.
