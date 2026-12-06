# Benchmark Results: Baseline RAG vs. Epistemic Memory Core

Reproducible, deterministic evaluation comparing a realistic **Baseline RAG** (hybrid lexical + cosine vector index with RRF fusion, mutable source upserts, and heuristic grounding) against **`EpistemicMemoryClient`** (`apps/agent_memory_sdk`) across **28 concrete test cases** spanning 4 failure classes (plus **4/4** positive controls verifying zero false rejections on valid inputs).

## Headline Metrics

| Metric | Baseline RAG | Epistemic Memory Core | Cases |
| :--- | :---: | :---: | :---: |
| **Stale Leak Rate** (post-rectification) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Misattribution Leak Rate** (`atribuicao.py`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **False Claim Acceptance Rate** (`lab-assurance-2`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Replay Drift Rate** (across restarts & edits) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Overall Epistemic Failure Rate** | **100.0%** | **0.0%** | 28 |
| **Extra LLM Calls Required** | **0** | **0** | — |
| **Latency P50 / P95 (per case)** | 0.20 ms / 0.86 ms | 79.43 ms / 701.89 ms | 28 |
| **Positive Controls Passed** | — | **4/4** | 4 |

> **Note on latency:** Per-case timings measure end-to-end operational calls on initialized workspaces (excluding one-time `00_Manual/` template bootstrap). Baseline RAG runs strictly in-memory without ACID disk persistence, whereas `EpistemicMemoryClient` performs full OS file-locked Markdown writes, SQLite `PRAGMA synchronous=FULL` commits, SHA-256 verification, cascade invalidation, and client restarts with **0 extra LLM calls**.

## Per-Case Breakdown (28 Cases)

| Case ID | Class | Baseline RAG | Epistemic Memory Core | EMC Latency |
| :--- | :--- | :--- | :--- | :---: |
| `stale-01-eng-quote-opex` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 472.04 ms |
| `stale-02-eng-decision-cascade` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=4, excluded_stale=4, leaked=0) | 758.21 ms |
| `stale-03-receipt-invalidation` | `stale_after_rectification` | LEAK/FAIL (cached receipt stayed verified) | PASS (receipt transitioned to stale) | 308.18 ms |
| `stale-04-legal-msa-notice` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 444.50 ms |
| `stale-05-legal-addendum-chain` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=1, excluded_stale=1, leaked=0) | 597.28 ms |
| `stale-06-pricing-tier-update` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 443.64 ms |
| `stale-07-sla-incident-policy` | `stale_after_rectification` | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=4, excluded_stale=4, leaked=0) | 768.67 ms |
| `attr-01-speaker-swap-assertion` | `cross_speaker_misattribution` | LEAK/FAIL (stored swapped-speaker fact) | PASS (blocked: trecho identifica outra pessoa) | 22.32 ms |
| `attr-02-numeric-swap-same-speaker` | `cross_speaker_misattribution` | LEAK/FAIL (stored mismatched numeric value) | PASS (blocked: valor numérico não corresponde ao trecho do sujeito) | 13.54 ms |
| `attr-03-external-publication-first-person` | `cross_speaker_misattribution` | LEAK/FAIL (attributed article 1st-person to owner) | PASS (blocked: sujeito não explicitado no trecho) | 14.35 ms |
| `attr-04-external-doc-first-person-answer` | `cross_speaker_misattribution` | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (pronome da evidência não identifica o sujeito da resposta)) | 12.61 ms |
| `attr-05-unresolved-pronoun-answer` | `cross_speaker_misattribution` | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (pronome da evidência não identifica o sujeito da resposta)) | 13.56 ms |
| `attr-06-subject-object-inversion` | `cross_speaker_misattribution` | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (informação da resposta apoiada somente em trecho de outra pessoa)) | 13.12 ms |
| `attr-07-cross-speaker-second-person-answer` | `cross_speaker_misattribution` | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (informação da resposta apoiada somente em trecho de outra pessoa)) | 11.57 ms |
| `claim-01-tampered-field` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['unsupported_value']) | 56.53 ms |
| `claim-02-tampered-sum` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['unsupported_value']) | 55.23 ms |
| `claim-03-disconnected-chain` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['disconnected_chain']) | 46.12 ms |
| `claim-04-cyclic-chain` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['cyclic_chain']) | 47.26 ms |
| `claim-05-stale-revision-pin` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['stale_reference']) | 47.62 ms |
| `claim-06-derived-as-primary` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['derived_is_not_primary']) | 48.09 ms |
| `claim-07-unbound-controlled-answer` | `tampered_claims` | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['answer_not_bound_to_claims']) | 47.04 ms |
| `replay-01-source-create-restart` | `idempotent_replay_stability` | LEAK/FAIL (created duplicate docs (2 entries)) | PASS (same id=cf45a613, replayed=True, sources=1) | 113.45 ms |
| `replay-02-historical-receipt-after-rectify` | `idempotent_replay_stability` | LEAK/FAIL (live doc overwritten to rev=2 (Rev 1 hash lost)) | PASS (historical rev=1, current_rev=2) | 230.68 ms |
| `replay-03-rectify-1to2-after-rev3` | `idempotent_replay_stability` | LEAK/FAIL (replay clobbered Rev 3 (90d) back to 60d) | PASS (preserved Rev 1->2 diff + live Rev 3 intact (replayed=True)) | 363.97 ms |
| `replay-04-key-reuse-conflict` | `idempotent_replay_stability` | LEAK/FAIL (silently overwrote budget 100000 -> 999999) | PASS (raised Conflict; original payload 100000 preserved) | 102.33 ms |
| `replay-05-derived-graph-restart` | `idempotent_replay_stability` | LEAK/FAIL (duplicated derived synthesis entries in index) | PASS (zero duplicates, audit issues=0, replayed=True) | 527.14 ms |
| `replay-06-decision-after-rectify` | `idempotent_replay_stability` | LEAK/FAIL (created duplicate active decision record) | PASS (same id, replayed=True, validity=needs_revalidation) | 589.63 ms |
| `replay-07-receipt-determinism` | `idempotent_replay_stability` | LEAK/FAIL (non-idempotent receipt_id generated on retry) | PASS (identical receipt_id=4a1c5f521b54, replayed=True) | 271.13 ms |

## Reproduce Locally

```bash
# Linux / macOS
CEREBRO_PESSOAL_ACESSO=permitido PYTHONUTF8=1 PYTHONPATH=src ./.venv/bin/python benchmarks/stale_rag_vs_emc.py --markdown
CEREBRO_PESSOAL_ACESSO=permitido PYTHONUTF8=1 PYTHONPATH=src ./.venv/bin/python benchmarks/stale_rag_vs_emc.py --json
```

```powershell
# Windows PowerShell 5.1
$env:CEREBRO_PESSOAL_ACESSO="permitido"; $env:PYTHONUTF8="1"; $env:PYTHONPATH="src"
.\.venv\Scripts\python.exe benchmarks/stale_rag_vs_emc.py --markdown
```

## Measured Environment

- **Python:** `3.12.10`
- **Platform:** `Windows-11-10.0.26200-SP0`
- **Retrieval Mode:** `lexical_and_graph (zero external model download)`
- **Total Benchmark Wall Time:** `18557.36 ms`
- **Temporary Workspaces:** isolated under `testes_temporarios/` and automatically deleted on exit (`workspace_cleaned_up=True`)
