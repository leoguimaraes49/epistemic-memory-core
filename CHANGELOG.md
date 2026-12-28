# Changelog

## 0.6.0 (2026-12-28)

### Security

- The gateway printed the operator token when it started, so it could end up in a log. It is no longer printed, and if anything else tries to write it to the output it is replaced by `<redacted>`. **If you ran 0.5.9 or earlier with the output going to a file or a service log, generate a new token.**
- Attribution rules now also cover reported speech ("Ana said that Bruno approved…") and a number that is only part of a longer number in the source.

### Fixed

- A note edited outside the engine stopped every search. Now only that note, and whatever depends on it, leaves the results. `emc notas-isoladas` lists them and `emc reconciliar-edicao` accepts or rejects the edit. Two core tests that expected the full stop were changed to match; the old behaviour is still available with `strict=True`.
- Reading while another process writes could report a conflict that did not exist, or fail on a file that had just been created.
- If the process died while a source was being corrected, every search stopped and repeating the correction did not help. In the SDK, the gateway and the dossier, repeating it now finishes the interrupted write.
- Excluding a source left copies of its text in the internal state folder.
- If you asked the gateway for a port that was busy, it moved to another one without saying so. It now stops with exit code 75. Without `CEREBRO_PESSOAL_ACESSO=permitido` it stops with exit code 64 instead of starting and refusing every request.

### Added

- `examples/quickstart.py`, which needs only Python.
- `benchmarks/staleness_eval.py`, which compares three strategies and also counts what the engine gets wrong.
- A new architecture page, a setup guide and pages for the SDK, the gateway and the dossier, all in English and Portuguese.
- The README examples, the figures and the English MCP server are now tested in CI.

### Changed

- New README, figures and web pages. The pages follow the light or dark theme of the system, work with the keyboard and no longer show raw JSON as the main result.
- In the gateway page, the example that corrects a source now always corrects the quote. It could pick the meeting notes instead.
- `benchmarks/RESULTS.md` explains that its 28 cases are behaviour checks and that the baseline fails them by construction.

### Removed

- The animated demo, the old architecture images and the script that drew them. `docs/guias/ARQUITETURA.md` became `docs/architecture.pt-BR.md`.

## 0.5.9 and earlier

See the [releases](https://github.com/leoguimaraes49/epistemic-memory-core/releases).
