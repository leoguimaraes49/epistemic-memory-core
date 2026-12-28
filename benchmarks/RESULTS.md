# Benchmark Results: Baseline RAG vs. Epistemic Memory Core

Reproducible, deterministic evaluation comparing a simple **Baseline RAG** (hybrid lexical + cosine vector index with RRF fusion, mutable source upserts, and heuristic grounding) against **`EpistemicMemoryClient`** (`apps/agent_memory_sdk`) across **28 concrete test cases** spanning 4 failure classes (plus **4/4** positive controls verifying zero false rejections on valid inputs).

## Headline Metrics

> **How to read this table.** These are 28 hand-written checks, seven per guarantee, not a sample of real traffic. The baseline has no revision links, no attribution rules and no claim checks, so it fails every one of them by construction. Read it as a list of behaviours the engine is tested for, not as a measured advantage over RAG in general. For a comparison that includes a stronger alternative, and what the engine gets wrong, see [`staleness_eval.py`](staleness_eval.py).

| Metric | Baseline RAG | Epistemic Memory Core | Cases |
| :--- | :---: | :---: | :---: |
| **Stale Leak Rate** (post-rectification) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Misattribution Leak Rate** (`atribuicao.py`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **False Claim Acceptance Rate** (`lab-assurance-2`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Replay Drift Rate** (across restarts & edits) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Overall Epistemic Failure Rate** | **100.0%** | **0.0%** | 28 |
| **Extra LLM Calls Required** | **0** | **0** | — |
| **Multi-Step Workflow Latency P50 / P95** *(1–8 chained ops/case)* | 0.20 ms / 0.96 ms *(RAM-only)* | 58.98 ms / 518.14 ms *(ACID disk)* | 28 |
| **Single-Op P50** *(Firewall / Warm Recall / ACID Write)* | — / — / 19.80 ms *(SQLite `FULL`)* | 8.84 ms / 31.66 ms / 61.32 ms | 5 runs |
| **Positive Controls Passed** | — | **4/4** | 4 |

> **Understanding the latency numbers (apples-to-apples):**
> - **Multi-Step Workflow P50/P95** covers entire benchmark cases ranging from **1 single check** (`attr-*`) up to **6–8 chained ACID disk writes + client restarts** (`stale-02`, `stale-07`, `replay-05`, `replay-06`).
> - **Volatile RAM vs. ACID Disk:** The default Baseline RAG is a volatile in-memory Python `dict` (loses state on crash). On this exact filesystem, simply adding SQLite `PRAGMA synchronous=FULL` persistence to Baseline RAG raises a single write to **19.80 ms** and the 4-step `stale-01` workflow to **65.88 ms** — while STILL leaking **100.0%** of stale summaries.
> - **Epistemic Memory Core** pays the OS durability floor (`PRAGMA synchronous=FULL` + `os.fsync` + OS exclusive file locks + raw-byte SHA-256) to deliver **0.0% epistemic failure** with **0 extra LLM calls** (cold recall **36.24 ms**, warm recall **31.66 ms**, firewall rejection **8.84 ms**).

## Per-Operation Latency Breakdown (Single SDK Calls)

| Operation | P50 (ms) | P95 (ms) | Runs | What Happens on Disk |
| :--- | :---: | :---: | :---: | :--- |
| `assert_fact (firewall block)` | 8.84 ms | 13.26 ms | 5 | Deterministic cross-speaker rejection (0 disk writes) |
| `recall_context (warm cache)` | 31.66 ms | 34.24 ms | 5 | Cached lexical + graph retrieval hit (stale records excluded) |
| `verify_claims (replay)` | 11.57 ms | 13.58 ms | 5 | Idempotent `lab-assurance-2` receipt re-verification |
| `recall_context (cold)` | 36.24 ms | 60.72 ms | 5 | Lexical + graph RRF search + SQLite cache persist |
| `verify_claims (new proof)` | 40.10 ms | 47.66 ms | 5 | Zero-LLM RFC-6901 field/sum proof + atomic JSON receipt |
| `remember_source` | 61.32 ms | 65.45 ms | 5 | ACID Markdown write + OS exclusive lock + `fsync` + SHA-256 |
| `synthesize` | 70.58 ms | 85.43 ms | 5 | Derived record write + rev-pinned lineage validation |
| `assert_fact (accepted)` | 93.84 ms | 105.35 ms | 5 | Attribution firewall pass + ACID write + op receipt |
| `rectify_source + cascade` | 105.60 ms | 114.46 ms | 5 | Optimistic rev bump + historical archive + stale cascade + receipt invalidation |

## Fair Durability Comparison: Volatile RAM vs. SQLite `synchronous=FULL` vs. EMC

| Persistence Tier | Single Write (P50) | 4-Op `stale-01` Workflow (P50) | Stale Leak Rate | Crash-Safe ACID + Governance |
| :--- | :---: | :---: | :---: | :--- |
| **Baseline RAG (RAM-only `dict`)** | 0.15 ms | 0.57 ms | **100.0%** | None (volatile RAM, no lineage/firewall) |
| **Baseline RAG (SQLite `synchronous=FULL`)** | 19.80 ms | 65.88 ms | **100.0%** | SQLite `FULL` commits only (still leaks stale docs) |
| **Epistemic Memory Core (SDK + ACID)** | 61.32 ms | 250.45 ms | **0.0%** | SQLite `FULL` + OS-locked Markdown + `fsync` + SHA-256 + cascade + firewall + `lab-assurance-2` |

## Per-Case Breakdown (28 Cases)

| Case ID | Class | Workflow Ops | Baseline RAG | Epistemic Memory Core | EMC Latency |
| :--- | :--- | :--- | :--- | :--- | :---: |
| `stale-01-eng-quote-opex` | `stale_after_rectification` | 4 ops (3 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 250.45 ms |
| `stale-02-eng-decision-cascade` | `stale_after_rectification` | 7 ops (6 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=4, excluded_stale=4, leaked=0) | 562.88 ms |
| `stale-03-receipt-invalidation` | `stale_after_rectification` | 4 ops (src + verify + rectify + receipt) | LEAK/FAIL (cached receipt stayed verified) | PASS (receipt transitioned to stale) | 232.88 ms |
| `stale-04-legal-msa-notice` | `stale_after_rectification` | 4 ops (3 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 293.05 ms |
| `stale-05-legal-addendum-chain` | `stale_after_rectification` | 5 ops (4 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=1, excluded_stale=1, leaked=0) | 344.57 ms |
| `stale-06-pricing-tier-update` | `stale_after_rectification` | 4 ops (3 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-2) | PASS (suspended=1, excluded_stale=1, leaked=0) | 291.45 ms |
| `stale-07-sla-incident-policy` | `stale_after_rectification` | 7 ops (6 ACID writes + recall) | LEAK/FAIL (stale derived doc returned in top-3) | PASS (suspended=4, excluded_stale=4, leaked=0) | 531.04 ms |
| `attr-01-speaker-swap-assertion` | `cross_speaker_misattribution` | 1 op (firewall check) | LEAK/FAIL (stored swapped-speaker fact) | PASS (blocked: trecho identifica outra pessoa) | 15.95 ms |
| `attr-02-numeric-swap-same-speaker` | `cross_speaker_misattribution` | 1 op (firewall check) | LEAK/FAIL (stored mismatched numeric value) | PASS (blocked: valor numérico não corresponde ao trecho do sujeito) | 7.74 ms |
| `attr-03-external-publication-first-person` | `cross_speaker_misattribution` | 1 op (firewall check) | LEAK/FAIL (attributed article 1st-person to owner) | PASS (blocked: sujeito não explicitado no trecho) | 7.11 ms |
| `attr-04-external-doc-first-person-answer` | `cross_speaker_misattribution` | 1 op (attribution check) | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (pronome da evidência não identifica o sujeito da resposta)) | 6.29 ms |
| `attr-05-unresolved-pronoun-answer` | `cross_speaker_misattribution` | 1 op (attribution check) | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (pronome da evidência não identifica o sujeito da resposta)) | 6.81 ms |
| `attr-06-subject-object-inversion` | `cross_speaker_misattribution` | 1 op (attribution check) | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (informação da resposta apoiada somente em trecho de outra pessoa)) | 6.74 ms |
| `attr-07-cross-speaker-second-person-answer` | `cross_speaker_misattribution` | 1 op (attribution check) | LEAK/FAIL (grounding=accepted) | PASS (status=rejected (informação da resposta apoiada somente em trecho de outra pessoa)) | 6.48 ms |
| `claim-01-tampered-field` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['unsupported_value']) | 39.51 ms |
| `claim-02-tampered-sum` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['unsupported_value']) | 37.59 ms |
| `claim-03-disconnected-chain` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['disconnected_chain']) | 30.75 ms |
| `claim-04-cyclic-chain` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['cyclic_chain']) | 31.17 ms |
| `claim-05-stale-revision-pin` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['stale_reference']) | 28.64 ms |
| `claim-06-derived-as-primary` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['derived_is_not_primary']) | 29.59 ms |
| `claim-07-unbound-controlled-answer` | `tampered_claims` | 1 op (lab-assurance-2 verify) | LEAK/FAIL (heuristic status=verified) | PASS (status=rejected, reasons=['answer_not_bound_to_claims']) | 38.25 ms |
| `replay-01-source-create-restart` | `idempotent_replay_stability` | 3 ops (write + restart + replay) | LEAK/FAIL (created duplicate docs (2 entries)) | PASS (same id=dd592670, replayed=True, sources=1) | 87.33 ms |
| `replay-02-historical-receipt-after-rectify` | `idempotent_replay_stability` | 4 ops (write + rectify + restart + replay) | LEAK/FAIL (live doc overwritten to rev=2 (Rev 1 hash lost)) | PASS (historical rev=1, current_rev=2) | 189.55 ms |
| `replay-03-rectify-1to2-after-rev3` | `idempotent_replay_stability` | 6 ops (3 writes + restart + replay + read) | LEAK/FAIL (replay clobbered Rev 3 (90d) back to 60d) | PASS (preserved Rev 1->2 diff + live Rev 3 intact (replayed=True)) | 300.60 ms |
| `replay-04-key-reuse-conflict` | `idempotent_replay_stability` | 4 ops (write + restart + conflict + read) | LEAK/FAIL (silently overwrote budget 100000 -> 999999) | PASS (raised Conflict; original payload 100000 preserved) | 78.45 ms |
| `replay-05-derived-graph-restart` | `idempotent_replay_stability` | 8 ops (4 writes + restart + 2 replays + audit) | LEAK/FAIL (duplicated derived synthesis entries in index) | PASS (zero duplicates, audit issues=0, replayed=True) | 351.34 ms |
| `replay-06-decision-after-rectify` | `idempotent_replay_stability` | 7 ops (5 ACID writes + restart + replay) | LEAK/FAIL (created duplicate active decision record) | PASS (same id, replayed=True, validity=needs_revalidation) | 494.18 ms |
| `replay-07-receipt-determinism` | `idempotent_replay_stability` | 4 ops (write + verify + restart + replay) | LEAK/FAIL (non-idempotent receipt_id generated on retry) | PASS (identical receipt_id=4a1c5f521b54, replayed=True) | 124.48 ms |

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
- **Total Benchmark Wall Time:** `19979.45 ms`
- **Temporary Workspaces:** isolated under `testes_temporarios/` and automatically deleted on exit (`workspace_cleaned_up=True`)
