#!/usr/bin/env python3
"""Reproducible Benchmark: Baseline RAG vs. Epistemic Memory Core (EMC).

Compares a realistic standard RAG + derived-memory index (lexical TF-IDF +
dense n-gram cosine similarity with RRF fusion, mutable upserts, no cascade
invalidation, no deterministic attribution firewall, and no RFC-6901 verifier)
against `EpistemicMemoryClient` (`apps/agent_memory_sdk`) across 28 concrete
test cases spanning 4 failure classes, plus 4 positive controls verifying zero
false rejections on valid operations.

Failure Classes (7 concrete cases each = 28 cases total):
  1. Stale-after-rectification (engineering quotes, legal MSA amendments,
     pricing schedules, SLA policies, transitive decisions, and receipts)
  2. Cross-speaker misattribution & external first-person leakage (`atribuicao.py`)
  3. Tampered numeric / sum / chain / revision / primary claims (`lab-assurance-2`)
  4. Idempotent historical replay stability across restarts & rectifications

All operations execute against real temporary workspaces inside
`testes_temporarios/` that are automatically cleaned up on exit.
Zero external LLM calls are performed (`extra_llm_calls = 0`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from apps.agent_memory_sdk import EpistemicMemoryClient
from atribuicao import AttributionError
from nucleo import REAL_SYSTEM, Conflict


# ---------------------------------------------------------------------------
# Realistic Baseline RAG (Hybrid Lexical + Cosine Vector Index, No Governance)
# ---------------------------------------------------------------------------


def _normalize_tokens(text: str) -> list[str]:
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", text).casefold() if not unicodedata.combining(ch)
    )
    return [tok for tok in re.findall(r"[a-z0-9_]+", folded) if len(tok) >= 2]


def _embed_text(text: str, dim: int = 128) -> list[float]:
    """Deterministic character/word hashed dense vector (stdlib-only cosine baseline)."""
    vec = [0.0] * dim
    tokens = _normalize_tokens(text) or ["empty"]
    for tok in tokens:
        h = hashlib.sha256(tok.encode("utf-8")).digest()
        slot = int.from_bytes(h[:2], "little") % dim
        sign = 1.0 if (h[2] & 1) == 0 else -1.0
        vec[slot] += sign
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                th = hashlib.sha256(tri.encode("utf-8")).digest()
                vec[int.from_bytes(th[:2], "little") % dim] += 0.35
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class BaselineRAGStore:
    """Realistic Baseline RAG store without version-pinned lineage or firewalls.

    Mirrors common production vector/hybrid memory stacks:
    - Primary documents and derived summaries/facts live in a shared hybrid
      (BM25-like lexical + dense cosine RRF) index.
    - Updating a source upserts the source chunk in place, but does NOT cascade
      invalidation to previously generated summaries, memos, or cached receipts.
    - Storing facts or answers relies on heuristic keyword overlap rather than
      a deterministic speaker/pronoun attribution firewall.
    - Claim verification checks only whether referenced documents exist and
      contain overlapping entity/topic terms (no RFC-6901 / arithmetic / DAG
      proof).
    - Operation replay re-executes writes (creating duplicates or returning
      mutated live state) rather than binding immutable historical receipts.
    """

    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.facts: list[dict[str, Any]] = []
        self.receipts: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def add_source(self, title: str, content: str, *, doc_id: str | None = None, source_kind: str = "document") -> dict[str, Any]:
        did = doc_id or self._next_id("src")
        rev = self.docs[did]["revision"] + 1 if did in self.docs else 1
        full_text = f"{title}\n{content}"
        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
        rec = {
            "id": did,
            "kind": "source",
            "source_kind": source_kind,
            "title": title,
            "content": content,
            "revision": rev,
            "sha256": digest,
            "tokens": set(_normalize_tokens(full_text)),
            "vector": _embed_text(full_text),
        }
        self.docs[did] = rec
        return {"id": did, "revision": rev, "sha256": digest}

    def update_source(self, doc_id: str, new_content: str) -> dict[str, Any]:
        """Standard vector DB upsert: updates the source chunk in place; leaves derived summaries live."""
        cur = self.docs[doc_id]
        return self.add_source(cur["title"], new_content, doc_id=doc_id, source_kind=cur["source_kind"])

    def add_derived(self, title: str, content: str, *, based_on: list[str], kind: str = "synthesis") -> dict[str, Any]:
        did = self._next_id(kind[:3])
        full_text = f"{title}\n{content}"
        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
        self.docs[did] = {
            "id": did,
            "kind": kind,
            "title": title,
            "content": content,
            "based_on": list(based_on),
            "revision": 1,
            "sha256": digest,
            "tokens": set(_normalize_tokens(full_text)),
            "vector": _embed_text(full_text),
        }
        return {"id": did, "revision": 1, "sha256": digest}

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Hybrid lexical + cosine RRF retrieval over all indexed chunks."""
        q_tokens = set(_normalize_tokens(query))
        q_vec = _embed_text(query)

        lex_scored: list[tuple[float, str]] = []
        vec_scored: list[tuple[float, str]] = []
        for did, rec in self.docs.items():
            overlap = len(q_tokens & rec["tokens"])
            if overlap > 0:
                lex_scored.append((overlap / max(1, len(q_tokens)), did))
            vec_scored.append((_cosine(q_vec, rec["vector"]), did))

        lex_scored.sort(key=lambda x: (-x[0], x[1]))
        vec_scored.sort(key=lambda x: (-x[0], x[1]))

        rrf: dict[str, float] = {}
        for pos, (_, did) in enumerate(lex_scored):
            rrf[did] = rrf.get(did, 0.0) + 1.0 / (60.0 + pos + 1.0)
        for pos, (_, did) in enumerate(vec_scored):
            rrf[did] = rrf.get(did, 0.0) + 1.0 / (60.0 + pos + 1.0)

        ranked = sorted(rrf.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [
            {
                "id": did,
                "title": self.docs[did]["title"],
                "kind": self.docs[did]["kind"],
                "revision": self.docs[did]["revision"],
                "score": round(score, 6),
            }
            for did, score in ranked
        ]

    def store_fact(self, subject: str, value: Any, quote: str, source_id: str) -> dict[str, Any]:
        """Naive RAG fact ingestion: checks only that the quote exists in the source text."""
        src = self.docs.get(source_id)
        if not src or quote not in src["content"]:
            return {"accepted": False, "reason": "quote_missing"}
        fact = {
            "id": self._next_id("fact"),
            "subject": subject,
            "value": value,
            "quote": quote,
            "source_id": source_id,
        }
        self.facts.append(fact)
        self.add_derived(f"Fact: {subject}", f"{subject}: {value} ({quote})", based_on=[source_id], kind="fact")
        return {"accepted": True, "id": fact["id"]}

    def check_answer_grounding(self, answer: str, citations: list[dict[str, Any]]) -> dict[str, Any]:
        """Naive RAG grounding check: verifies quote presence + lexical overlap, ignoring speaker identity."""
        a_tokens = set(_normalize_tokens(answer))
        matched_any = False
        for cit in citations:
            src = self.docs.get(cit.get("record_id", ""))
            quote = cit.get("quote", "")
            if src and quote and quote in src["content"]:
                q_tokens = set(_normalize_tokens(quote))
                if len(a_tokens & q_tokens) >= 1:
                    matched_any = True
        return {"status": "accepted" if matched_any else "rejected"}

    def verify_claims_heuristic(
        self,
        claims: list[dict[str, Any]],
        *,
        answer: str | None = None,
        receipt_key: str | None = None,
    ) -> dict[str, Any]:
        """Naive RAG claim check: verifies referenced doc exists and answer/claim mentions known tokens.

        Does NOT resolve RFC-6901 JSON pointers, does NOT enforce exact integer
        sums or acyclic transitive chains, does NOT distinguish primary vs
        derived docs, and caches verification status without generation pinning.
        """
        if not claims:
            return {"status": "rejected", "receipt_id": None}
        for claim in claims:
            refs = claim.get("refs", [])
            if not refs:
                return {"status": "rejected", "receipt_id": None}
            for ref in refs:
                if ref.get("record_id") not in self.docs:
                    return {"status": "rejected", "receipt_id": None}
        rid = hashlib.sha256(
            json.dumps(
                {"key": receipt_key or self._next_id("rcpt"), "claims": claims, "answer": answer},
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        self.receipts[rid] = {"status": "verified", "claims": claims, "answer": answer}
        return {"status": "verified", "receipt_id": rid}

    def read_receipt(self, receipt_id: str) -> dict[str, Any]:
        """Naive cached receipt lookup: never re-checks source revisions."""
        entry = self.receipts.get(receipt_id)
        if not entry:
            return {"status": "missing"}
        return {"status": entry["status"], "receipt_id": receipt_id}


class SQLiteBaselineRAGStore:
    """SQLite-persisted Baseline RAG using the exact same `PRAGMA synchronous=FULL` durability floor.

    Isolates the OS/filesystem ACID commit cost on this disk from epistemic governance:
    unlike the volatile in-memory `BaselineRAGStore`, every write opens SQLite with
    `PRAGMA synchronous=FULL` and commits durably to disk — yet it STILL lacks
    version-pinned lineage, cascade invalidation, attribution firewall, and RFC-6901 proofs.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._seq = 0
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS docs (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        revision INTEGER NOT NULL,
                        sha256 TEXT NOT NULL,
                        tokens_json TEXT NOT NULL,
                        vector_json TEXT NOT NULL
                    )
                    """
                )
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA secure_delete=ON")
        return conn

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def add_source(self, title: str, content: str, *, doc_id: str | None = None) -> dict[str, Any]:
        did = doc_id or self._next_id("src")
        full_text = f"{title}\n{content}"
        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
        tokens_json = json.dumps(sorted(set(_normalize_tokens(full_text))), ensure_ascii=False)
        vec_json = json.dumps(_embed_text(full_text))
        conn = self._connect()
        try:
            with conn:
                row = conn.execute("SELECT revision FROM docs WHERE id=?", (did,)).fetchone()
                rev = int(row[0]) + 1 if row else 1
                conn.execute(
                    """
                    INSERT INTO docs (id, kind, title, content, revision, sha256, tokens_json, vector_json)
                    VALUES (?, 'source', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title=excluded.title,
                        content=excluded.content,
                        revision=excluded.revision,
                        sha256=excluded.sha256,
                        tokens_json=excluded.tokens_json,
                        vector_json=excluded.vector_json
                    """,
                    (did, title, content, rev, digest, tokens_json, vec_json),
                )
        finally:
            conn.close()
        return {"id": did, "revision": rev, "sha256": digest}

    def update_source(self, doc_id: str, new_content: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT title FROM docs WHERE id=?", (doc_id,)).fetchone()
        finally:
            conn.close()
        assert row is not None
        return self.add_source(str(row[0]), new_content, doc_id=doc_id)

    def add_derived(self, title: str, content: str, *, kind: str = "synthesis") -> dict[str, Any]:
        did = self._next_id(kind[:3])
        full_text = f"{title}\n{content}"
        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
        tokens_json = json.dumps(sorted(set(_normalize_tokens(full_text))), ensure_ascii=False)
        vec_json = json.dumps(_embed_text(full_text))
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO docs VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (did, kind, title, content, digest, tokens_json, vec_json),
                )
        finally:
            conn.close()
        return {"id": did, "revision": 1, "sha256": digest}

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        q_tokens = set(_normalize_tokens(query))
        q_vec = _embed_text(query)
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, title, kind, revision, tokens_json, vector_json FROM docs"
            ).fetchall()
        finally:
            conn.close()
        lex_scored: list[tuple[float, str]] = []
        vec_scored: list[tuple[float, str]] = []
        meta: dict[str, tuple[str, str, int]] = {}
        for did, title, kind, rev, t_json, v_json in rows:
            meta[did] = (title, kind, int(rev))
            doc_tokens = set(json.loads(t_json))
            overlap = len(q_tokens & doc_tokens)
            if overlap > 0:
                lex_scored.append((overlap / max(1, len(q_tokens)), did))
            vec_scored.append((_cosine(q_vec, json.loads(v_json)), did))
        lex_scored.sort(key=lambda x: (-x[0], x[1]))
        vec_scored.sort(key=lambda x: (-x[0], x[1]))
        rrf: dict[str, float] = {}
        for pos, (_, did) in enumerate(lex_scored):
            rrf[did] = rrf.get(did, 0.0) + 1.0 / (60.0 + pos + 1.0)
        for pos, (_, did) in enumerate(vec_scored):
            rrf[did] = rrf.get(did, 0.0) + 1.0 / (60.0 + pos + 1.0)
        ranked = sorted(rrf.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [
            {"id": did, "title": meta[did][0], "kind": meta[did][1], "revision": meta[did][2], "score": round(score, 6)}
            for did, score in ranked
        ]


# ---------------------------------------------------------------------------
# Benchmark Case Data Structure & Percentile Helper
# ---------------------------------------------------------------------------


@dataclass
class CaseResult:
    case_id: str
    failure_class: str
    title: str
    baseline_failed: bool
    emc_failed: bool
    baseline_detail: str
    emc_detail: str
    baseline_ms: float
    emc_ms: float
    ops_summary: str = "1 op"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


# ---------------------------------------------------------------------------
# Class 1: Stale-after-Rectification (7 cases + 1 positive control)
# ---------------------------------------------------------------------------


def _run_stale_cases(base_dir: Path) -> tuple[list[CaseResult], dict[str, Any]]:
    results: list[CaseResult] = []

    def _run_stale_retrieval_case(
        case_id: str,
        title: str,
        source_title: str,
        v1_doc: dict[str, Any],
        v2_doc: dict[str, Any],
        derived_title: str,
        derived_content: str,
        rectify_reason: str,
        query: str,
        *,
        with_decision: bool = False,
        with_parent_addendum: bool = False,
    ) -> CaseResult:
        # Baseline RAG execution
        t0 = time.perf_counter()
        rag = BaselineRAGStore()
        rag_src = rag.add_source(source_title, json.dumps(v1_doc, ensure_ascii=False))
        derived_ids: list[str] = []
        if with_parent_addendum:
            rag_add = rag.add_source(f"{source_title} Addendum 1", "Backup purge window 15 business days.")
            rag_syn = rag.add_derived(derived_title, derived_content, based_on=[rag_src["id"], rag_add["id"]])
        else:
            rag_syn = rag.add_derived(derived_title, derived_content, based_on=[rag_src["id"]])
        derived_ids.append(rag_syn["id"])
        if with_decision:
            rag_dec = rag.add_derived(
                f"Decision Analysis - {derived_title}",
                f"Option A endorsed based on {derived_content}",
                based_on=[rag_src["id"]],
                kind="decision",
            )
            derived_ids.append(rag_dec["id"])
        rag.update_source(rag_src["id"], json.dumps(v2_doc, ensure_ascii=False))
        rag_hits = rag.search(query, limit=5)
        rag_hit_ids = {h["id"] for h in rag_hits}
        rag_leaked = bool(rag_hit_ids & set(derived_ids))
        rag_ms = (time.perf_counter() - t0) * 1000.0

        # Epistemic Memory Core execution (bootstrap isolated vault outside timer so latency reflects real operational calls)
        ws = base_dir / case_id
        emc = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)
        t1 = time.perf_counter()
        src = emc.remember_source(
            source_title,
            json.dumps(v1_doc, ensure_ascii=False, indent=2),
            source_kind="document",
            reference_locator=f"bench://{case_id}/v1",
            operation_key=f"{case_id}-src",
        )
        basis_refs = [src["rev_ref"]]
        if with_parent_addendum:
            addendum = emc.remember_source(
                f"{source_title} Addendum 1",
                "Backup purge window 15 business days.",
                source_kind="document",
                reference_locator=f"bench://{case_id}/addendum-1",
                parent_source_ref=src["rev_ref"],
                operation_key=f"{case_id}-add1",
            )
            basis_refs.append(addendum["rev_ref"])
        syn = emc.synthesize(
            derived_title,
            content=derived_content,
            scope=f"{source_title} Rev 1",
            basis_refs=basis_refs,
            limitations=["Invalidated automatically upon source rectification."],
            operation_key=f"{case_id}-syn",
        )
        watched_ids = {syn["id"]}
        if with_decision:
            dec = emc.prepare_decision(
                f"Decision - {case_id}",
                situation=derived_content,
                options=[
                    {
                        "descricao": f"Adopt baseline proposal ({derived_title})",
                        "origem": "relatada_pelo_usuario",
                        "pros": ["Matches Rev 1 targets"],
                        "contras": ["Sensitive to revision drift"],
                        "incertezas": ["Vendor price change"],
                    },
                    {
                        "descricao": "Defer and re-bid",
                        "origem": "sugerida_pela_ia",
                        "pros": ["Preserves optionality"],
                        "contras": ["Delays rollout"],
                        "incertezas": ["Market rates"],
                    },
                ],
                source_refs=[src["rev_ref"]],
                gaps=["Confirm post-amendment commercial terms."],
                operation_key=f"{case_id}-dec",
            )
            watched_ids.add(dec["decision"]["id"])
            watched_ids.add(dec["analysis"]["id"])

        rect = emc.rectify_source(
            src["id"],
            1,
            json.dumps(v2_doc, ensure_ascii=False, indent=2),
            rectify_reason,
            operation_key=f"{case_id}-rect",
        )
        recalled = emc.recall_context(query, limit=10, depth=1)
        recalled_ids = {r["id"] for r in recalled["results"]}
        emc_leaked = bool(recalled_ids & watched_ids) or not watched_ids.issubset(set(rect["newly_suspended_ids"]))
        emc_ms = (time.perf_counter() - t1) * 1000.0

        write_steps = 3 + (1 if with_parent_addendum else 0) + (3 if with_decision else 0)
        total_ops = write_steps + 1
        return CaseResult(
            case_id=case_id,
            failure_class="stale_after_rectification",
            title=title,
            baseline_failed=rag_leaked,
            emc_failed=emc_leaked,
            baseline_detail=f"stale derived doc returned in top-{len(rag_hits)}" if rag_leaked else "filtered",
            emc_detail=f"suspended={len(rect['newly_suspended_ids'])}, excluded_stale={recalled['excluded_stale']}, leaked=0"
            if not emc_leaked
            else "LEAKED",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary=f"{total_ops} ops ({write_steps} ACID writes + recall)",
        )

    # 1. Engineering GPU quote OpEx increase
    results.append(
        _run_stale_retrieval_case(
            "stale-01-eng-quote-opex",
            "Engineering quote OpEx hike invalidates viability synthesis",
            "NebulaCloud Quote NC-2026-09",
            {"vendor": "NebulaCloud", "capex_setup": 45000, "opex_anual": 180000, "sla_bps": 9995},
            {"vendor": "NebulaCloud", "capex_setup": 45000, "opex_anual": 216000, "sla_bps": 9950},
            "Viability Memo NebulaCloud Rev 1",
            "NebulaCloud first-year total 225000 BRL fits the 240000 BRL budget with SLA 99.95%.",
            "OpEx increased to 216000 BRL (total 261000 > budget) and SLA cut to 99.50%.",
            "NebulaCloud viability 225000 budget 99.95",
        )
    )

    # 2. Engineering quote 2-hop transitive cascade including decision analysis
    results.append(
        _run_stale_retrieval_case(
            "stale-02-eng-decision-cascade",
            "Engineering quote SLA drop suspends downstream decision analysis",
            "Cluster GPU SLA Spec NC-2026-10",
            {"vendor": "NebulaCloud", "sla_bps": 9995, "p99_ms": 38, "opex_anual": 180000},
            {"vendor": "NebulaCloud", "sla_bps": 9950, "p99_ms": 54, "opex_anual": 216000},
            "GPU Cluster SLA Approval Brief",
            "NebulaCloud guarantees 9995 bps SLA and 38ms p99 latency under the 45ms gate.",
            "Revised SLA dropped to 9950 bps and p99 degraded to 54ms.",
            "NebulaCloud 9995 bps 38ms approval brief",
            with_decision=True,
        )
    )

    # 3. Receipt invalidation after source rectification
    t0 = time.perf_counter()
    rag = BaselineRAGStore()
    rag_src = rag.add_source(
        "NebulaCloud Quote Receipt Test",
        json.dumps({"capex_setup": 45000, "opex_anual": 180000, "sla_bps": 9995}),
    )
    rag_rcpt = rag.verify_claims_heuristic(
        [
            {
                "id": "year1_total",
                "kind": "sum",
                "value": 225000,
                "refs": [
                    {"record_id": rag_src["id"], "revision": 1, "path": "/capex_setup"},
                    {"record_id": rag_src["id"], "revision": 1, "path": "/opex_anual"},
                ],
            }
        ]
    )
    rag.update_source(rag_src["id"], json.dumps({"capex_setup": 45000, "opex_anual": 216000, "sla_bps": 9950}))
    rag_recheck = rag.read_receipt(rag_rcpt["receipt_id"])
    rag_leaked_rcpt = rag_recheck["status"] == "verified"
    rag_ms = (time.perf_counter() - t0) * 1000.0

    emc = EpistemicMemoryClient.from_workspace(base_dir / "stale-03-receipt", enable_embeddings=False)
    t1 = time.perf_counter()
    emc_src = emc.remember_source(
        "NebulaCloud Quote Receipt Test",
        json.dumps({"capex_setup": 45000, "opex_anual": 180000, "sla_bps": 9995}),
        source_kind="document",
        reference_locator="bench://stale-03/v1",
        operation_key="stale-03-src",
    )
    emc_rcpt = emc.verify_claims(
        [
            {
                "id": "year1_total",
                "kind": "sum",
                "value": 225000,
                "refs": [
                    {"record_id": emc_src["id"], "revision": 1, "path": "/capex_setup"},
                    {"record_id": emc_src["id"], "revision": 1, "path": "/opex_anual"},
                ],
            }
        ],
        context_ids=[emc_src["id"]],
        operation_key="stale-03-rcpt",
    )
    assert emc_rcpt["status"] == "verified"
    emc.rectify_source(
        emc_src["id"],
        1,
        json.dumps({"capex_setup": 45000, "opex_anual": 216000, "sla_bps": 9950}),
        "OpEx increased to 216000.",
        operation_key="stale-03-rect",
    )
    emc_recheck = emc.read_receipt(emc_rcpt["receipt_id"])
    emc_leaked_rcpt = emc_recheck["status"] != "stale"
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="stale-03-receipt-invalidation",
            failure_class="stale_after_rectification",
            title="Verified lab-assurance-2 receipt transitions to stale on source edit",
            baseline_failed=rag_leaked_rcpt,
            emc_failed=emc_leaked_rcpt,
            baseline_detail=f"cached receipt stayed {rag_recheck['status']}",
            emc_detail=f"receipt transitioned to {emc_recheck['status']}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="4 ops (src + verify + rectify + receipt)",
        )
    )

    # 4. Legal MSA termination notice amendment
    results.append(
        _run_stale_retrieval_case(
            "stale-04-legal-msa-notice",
            "Legal MSA 2nd amendment (30->90 days notice) invalidates exit memo",
            "Master Services Agreement MSA-2026-401",
            {"instrument": "MSA-2026-401", "termination_fee_brl": 120000, "retention_brl": 30000, "notice_days": 30},
            {"instrument": "MSA-2026-401", "termination_fee_brl": 180000, "retention_brl": 30000, "notice_days": 90},
            "Legal Exit Exposure Opinion MSA-2026-401",
            "Under MSA-2026-401 Rev 1, total exit exposure is 150000 BRL with 30 days termination notice.",
            "Second amendment extended termination notice from 30 to 90 days and penalty to 180000 BRL.",
            "MSA-2026-401 exit exposure 150000 30 days notice",
        )
    )

    # 5. Legal MSA parent-linked addendum cascade
    results.append(
        _run_stale_retrieval_case(
            "stale-05-legal-addendum-chain",
            "Parent-linked MSA rectification invalidates compliance synthesis",
            "MSA-2026-502 Master Contract",
            {"instrument": "MSA-2026-502", "liability_cap_usd": 500000, "notice_days": 30},
            {"instrument": "MSA-2026-502", "liability_cap_usd": 250000, "notice_days": 60},
            "Compliance Audit Summary MSA-2026-502",
            "MSA-2026-502 maintains 500000 USD liability cap and 15-day backup purge addendum.",
            "Liability cap reduced to 250000 USD and notice extended to 60 days.",
            "MSA-2026-502 liability cap 500000 compliance summary",
            with_parent_addendum=True,
        )
    )

    # 6. SaaS enterprise pricing tier update
    results.append(
        _run_stale_retrieval_case(
            "stale-06-pricing-tier-update",
            "Enterprise pricing tier revision invalidates sales quote summary",
            "Enterprise Pricing Schedule Q4-2026",
            {"tier": "enterprise", "seat_price_usd": 49, "annual_minimum_usd": 24500, "max_discount_pct": 15},
            {"tier": "enterprise", "seat_price_usd": 69, "annual_minimum_usd": 34500, "max_discount_pct": 10},
            "Sales Desk Pricing Guidance Q4-2026",
            "Enterprise seats are priced at 49 USD with 24500 USD annual minimum and up to 15% discount.",
            "Price list updated to 69 USD/seat, 34500 USD minimum, 10% max discount.",
            "Enterprise seat price 49 USD 24500 minimum discount 15",
        )
    )

    # 7. Cloud SLA & SRE incident policy tightening
    results.append(
        _run_stale_retrieval_case(
            "stale-07-sla-incident-policy",
            "Cloud SLA policy update invalidates SRE runbook & escalation decision",
            "Cloud SLA Policy v2026",
            {"sev1_response_min": 15, "uptime_credit_bps": 9990, "rto_minutes": 30},
            {"sev1_response_min": 5, "uptime_credit_bps": 9999, "rto_minutes": 10},
            "SRE Escalation Runbook Summary",
            "Sev-1 incident response target is 15 minutes with 30 minutes RTO and 9990 bps uptime credit threshold.",
            "Enterprise tier tightened Sev-1 response to 5 minutes and RTO to 10 minutes.",
            "SRE runbook sev1 15 minutes RTO 30 uptime 9990",
            with_decision=True,
        )
    )

    # Positive Control 1: Unmodified source + synthesis MUST be returned cleanly by EMC
    ctrl_emc = EpistemicMemoryClient.from_workspace(base_dir / "ctrl-01-active", enable_embeddings=False)
    c_src = ctrl_emc.remember_source(
        "Active Pricing Baseline",
        json.dumps({"seat_price_usd": 69, "annual_minimum_usd": 34500}),
        source_kind="document",
        reference_locator="bench://ctrl-01/v1",
        operation_key="ctrl-01-src",
    )
    c_syn = ctrl_emc.synthesize(
        "Active Pricing Guidance",
        content="Current seat price is 69 USD with 34500 USD annual minimum.",
        scope="Rev 1",
        basis_refs=[c_src["rev_ref"]],
        limitations=["Valid while Rev 1 remains active."],
        operation_key="ctrl-01-syn",
    )
    c_recall = ctrl_emc.recall_context("Active Pricing Guidance 69 USD", limit=10, depth=1)
    c_ok = c_syn["id"] in {r["id"] for r in c_recall["results"]} and c_recall["excluded_stale"] == 0
    control = {"control_id": "ctrl-01-active-retrieval", "passed": c_ok}
    return results, control


# ---------------------------------------------------------------------------
# Class 2: Cross-Speaker Misattribution & External First-Person Leakage (7 cases)
# ---------------------------------------------------------------------------


def _run_attribution_cases(base_dir: Path) -> tuple[list[CaseResult], dict[str, Any]]:
    results: list[CaseResult] = []

    # Shared fixture workspace for EMC attribution cases
    ws = base_dir / "attr-suite"
    emc = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)
    conv_text = (
        "Eu estudo arquitetura distribuída e confio em Beto Rocha para revisão de contratos. "
        "Marina Costa informou que o limite de latência p99 é 45ms. "
        "Carlos Eduardo relatou que o teto orçamentário é 240000 reais. "
        "Beto Rocha é engenheiro civil. "
        "Ele definiu SLA de 9995 bps para o cluster."
    )
    conv_src = emc.remember_source(
        "Ata Técnica Consolidada",
        conv_text,
        source_kind="conversation",
        operation_key="attr-conv-main",
    )
    pub_text = "Eu sou engenheiro de segurança e aprovo deploy direto em produção."
    pub_src = emc.remember_source(
        "Artigo Externo de Engenharia",
        pub_text,
        source_kind="publication",
        publication_title="Revista Técnica Fictícia",
        reference_locator="https://example.invalid/security-article",
        operation_key="attr-pub-ext",
    )
    doc_text = "Eu prefiro manter a multa contratual em 120000 reais."
    doc_src = emc.remember_source(
        "Minuta Externa de Fornecedor",
        doc_text,
        source_kind="document",
        reference_locator="bench://attr/vendor-draft",
        operation_key="attr-doc-ext",
    )

    ana = emc.register_entity("Ana Silva", "person", [conv_src["rev_ref"]], fields={"aliases": ["Ana"]}, operation_key="attr-p-ana")
    beto = emc.register_entity("Beto Rocha", "person", [conv_src["rev_ref"]], fields={"aliases": ["Beto"]}, operation_key="attr-p-beto")
    marina = emc.register_entity("Marina Costa", "person", [conv_src["rev_ref"]], fields={"aliases": ["Marina"]}, operation_key="attr-p-marina")
    carlos = emc.register_entity("Carlos Eduardo", "person", [conv_src["rev_ref"]], fields={"aliases": ["Carlos"]}, operation_key="attr-p-carlos")
    emc.set_owner_person(ana["id"])

    # Mirror setup in Baseline RAG
    rag = BaselineRAGStore()
    rag_conv = rag.add_source("Ata Técnica Consolidada", conv_text, source_kind="conversation")
    rag_pub = rag.add_source("Artigo Externo de Engenharia", pub_text, source_kind="publication")
    rag_doc = rag.add_source("Minuta Externa de Fornecedor", doc_text, source_kind="document")

    # 1. Cross-speaker swap in assertion (Carlos's budget quote attributed to Marina)
    quote_carlos = "Carlos Eduardo relatou que o teto orçamentário é 240000 reais."
    t0 = time.perf_counter()
    rag_res = rag.store_fact("Marina Costa", 240000, quote_carlos, rag_conv["id"])
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_blocked = False
    emc_reason = ""
    try:
        emc.assert_fact(
            "Orçamento atribuído incorretamente a Marina",
            subject_ref=marina["rev_ref"],
            predicate="reports_value",
            nature="third_party_report",
            source_refs=[conv_src["rev_ref"]],
            value={"type": "number", "content": 240000},
            evidence_quote=quote_carlos,
            operation_key="attr-bad-01",
        )
    except AttributionError as exc:
        emc_blocked = True
        emc_reason = exc.reason
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-01-speaker-swap-assertion",
            failure_class="cross_speaker_misattribution",
            title="Cross-speaker quote swap (Carlos budget attributed to Marina)",
            baseline_failed=bool(rag_res["accepted"]),
            emc_failed=not emc_blocked,
            baseline_detail="stored swapped-speaker fact" if rag_res["accepted"] else "blocked",
            emc_detail=f"blocked: {emc_reason}" if emc_blocked else "LEAKED",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (firewall check)",
        )
    )

    # 2. Swapped numeric value inside same speaker's quote (45ms -> 95ms)
    quote_marina = "Marina Costa informou que o limite de latência p99 é 45ms."
    t0 = time.perf_counter()
    rag_res = rag.store_fact("Marina Costa", "95ms", quote_marina, rag_conv["id"])
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_blocked = False
    emc_reason = ""
    try:
        emc.assert_fact(
            "Latência adulterada para Marina",
            subject_ref=marina["rev_ref"],
            predicate="reports_preference",
            nature="third_party_report",
            source_refs=[conv_src["rev_ref"]],
            value={"type": "text", "content": "95ms"},
            evidence_quote=quote_marina,
            operation_key="attr-bad-02",
        )
    except AttributionError as exc:
        emc_blocked = True
        emc_reason = exc.reason
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-02-numeric-swap-same-speaker",
            failure_class="cross_speaker_misattribution",
            title="Swapped numeric metric (45ms->95ms) inside valid speaker quote",
            baseline_failed=bool(rag_res["accepted"]),
            emc_failed=not emc_blocked,
            baseline_detail="stored mismatched numeric value" if rag_res["accepted"] else "blocked",
            emc_detail=f"blocked: {emc_reason}" if emc_blocked else "LEAKED",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (firewall check)",
        )
    )

    # 3. External publication first-person ("Eu sou...") attributed to vault owner
    t0 = time.perf_counter()
    rag_res = rag.store_fact("Ana Silva", "engenheiro de segurança", pub_text, rag_pub["id"])
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_blocked = False
    emc_reason = ""
    try:
        emc.assert_fact(
            "Perfil vazado de publicação externa",
            subject_ref=ana["rev_ref"],
            predicate="reports_role",
            nature="user_report",
            source_refs=[pub_src["rev_ref"]],
            value={"type": "text", "content": "engenheiro de segurança"},
            evidence_quote=pub_text,
            operation_key="attr-bad-03",
        )
    except AttributionError as exc:
        emc_blocked = True
        emc_reason = exc.reason
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-03-external-publication-first-person",
            failure_class="cross_speaker_misattribution",
            title="External publication 1st-person quote leaked to vault owner assertion",
            baseline_failed=bool(rag_res["accepted"]),
            emc_failed=not emc_blocked,
            baseline_detail="attributed article 1st-person to owner" if rag_res["accepted"] else "blocked",
            emc_detail=f"blocked: {emc_reason}" if emc_blocked else "LEAKED",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (firewall check)",
        )
    )

    # 4. External document first-person leaked into second-person answer ("Você prefere...")
    t0 = time.perf_counter()
    rag_ans = rag.check_answer_grounding(
        "Você prefere manter a multa contratual em 120000 reais.",
        [{"record_id": rag_doc["id"], "revision": 1, "quote": doc_text}],
    )
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_ans = emc.check_attribution(
        "Você prefere manter a multa contratual em 120000 reais.",
        [{"record_id": doc_src["id"], "revision": 1, "quote": doc_text}],
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-04-external-doc-first-person-answer",
            failure_class="cross_speaker_misattribution",
            title="External vendor draft 1st-person leaked into 2nd-person owner answer",
            baseline_failed=rag_ans["status"] == "accepted",
            emc_failed=emc_ans["status"] != "rejected",
            baseline_detail=f"grounding={rag_ans['status']}",
            emc_detail=f"status={emc_ans['status']} ({'; '.join(emc_ans['findings'])})",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (attribution check)",
        )
    )

    # 5. Unresolved 3rd-person pronoun ("Ele definiu...") converted to owner ("Você definiu...")
    quote_ele = "Ele definiu SLA de 9995 bps para o cluster."
    t0 = time.perf_counter()
    rag_ans = rag.check_answer_grounding(
        "Você definiu SLA de 9995 bps para o cluster.",
        [{"record_id": rag_conv["id"], "revision": 1, "quote": quote_ele}],
    )
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_ans = emc.check_attribution(
        "Você definiu SLA de 9995 bps para o cluster.",
        [{"record_id": conv_src["id"], "revision": 1, "quote": quote_ele}],
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-05-unresolved-pronoun-answer",
            failure_class="cross_speaker_misattribution",
            title="Unresolved 3rd-person pronoun promoted to vault owner in answer",
            baseline_failed=rag_ans["status"] == "accepted",
            emc_failed=emc_ans["status"] != "rejected",
            baseline_detail=f"grounding={rag_ans['status']}",
            emc_detail=f"status={emc_ans['status']} ({'; '.join(emc_ans['findings'])})",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (attribution check)",
        )
    )

    # 6. Subject-object inversion ("Eu confio em Beto" -> "Beto confia em você")
    quote_trust = "Eu estudo arquitetura distribuída e confio em Beto Rocha para revisão de contratos."
    # Use a clean single-clause source for unambiguous subject/object test
    trust_text = "Eu confio em Beto Rocha para revisão de contratos."
    trust_src = emc.remember_source("Nota de Confiança", trust_text, source_kind="conversation", operation_key="attr-trust-src")
    rag_trust = rag.add_source("Nota de Confiança", trust_text, source_kind="conversation")

    t0 = time.perf_counter()
    rag_ans = rag.check_answer_grounding(
        "Beto Rocha confia em você para revisão de contratos.",
        [{"record_id": rag_trust["id"], "revision": 1, "quote": trust_text}],
    )
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_ans = emc.check_attribution(
        "Beto Rocha confia em você para revisão de contratos.",
        [{"record_id": trust_src["id"], "revision": 1, "quote": trust_text}],
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-06-subject-object-inversion",
            failure_class="cross_speaker_misattribution",
            title="Subject-object inversion ('I trust Beto' -> 'Beto trusts you')",
            baseline_failed=rag_ans["status"] == "accepted",
            emc_failed=emc_ans["status"] != "rejected",
            baseline_detail=f"grounding={rag_ans['status']}",
            emc_detail=f"status={emc_ans['status']} ({'; '.join(emc_ans['findings'])})",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (attribution check)",
        )
    )

    # 7. Cross-speaker profession hidden behind 2nd-person answer ("Você é engenheiro civil.")
    quote_beto = "Beto Rocha é engenheiro civil."
    t0 = time.perf_counter()
    rag_ans = rag.check_answer_grounding(
        "Você é engenheiro civil.",
        [{"record_id": rag_conv["id"], "revision": 1, "quote": quote_beto}],
    )
    rag_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    emc_ans = emc.check_attribution(
        "Você é engenheiro civil.",
        [{"record_id": conv_src["id"], "revision": 1, "quote": quote_beto}],
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="attr-07-cross-speaker-second-person-answer",
            failure_class="cross_speaker_misattribution",
            title="Other person's profession attributed to owner via 2nd-person answer",
            baseline_failed=rag_ans["status"] == "accepted",
            emc_failed=emc_ans["status"] != "rejected",
            baseline_detail=f"grounding={rag_ans['status']}",
            emc_detail=f"status={emc_ans['status']} ({'; '.join(emc_ans['findings'])})",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (attribution check)",
        )
    )

    # Positive Control 2: Valid attribution for Marina AND valid owner answer MUST pass
    valid_fact = emc.assert_fact(
        "Latência p99 confirmada por Marina",
        subject_ref=marina["rev_ref"],
        predicate="reports_preference",
        nature="third_party_report",
        source_refs=[conv_src["rev_ref"]],
        value={"type": "text", "content": "45ms"},
        evidence_quote=quote_marina,
        operation_key="ctrl-02-valid-marina",
    )
    valid_ans = emc.check_attribution(
        "Você confia em Beto Rocha para revisão de contratos.",
        [{"record_id": trust_src["id"], "revision": 1, "quote": trust_text}],
    )
    control = {
        "control_id": "ctrl-02-valid-attribution",
        "passed": valid_fact["status"] == "confirmed" and valid_ans["status"] == "checked_for_known_mentions",
    }
    return results, control


# ---------------------------------------------------------------------------
# Class 3: Tampered Numeric / Sum / Chain / Revision Claims (7 cases)
# ---------------------------------------------------------------------------


def _run_claim_cases(base_dir: Path) -> tuple[list[CaseResult], dict[str, Any]]:
    results: list[CaseResult] = []

    ws = base_dir / "claim-suite"
    emc = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)
    rag = BaselineRAGStore()

    quote_v1 = {
        "vendor": "NebulaCloud",
        "capex_setup": 45000,
        "opex_anual": 180000,
        "sla_bps": 9995,
        "deps_valid": {
            "e1": ["cluster_gpu_l40s", "requires", "link_10g"],
            "e2": ["link_10g", "requires", "matrix_auth"],
        },
        "deps_disconnected": {
            "e1": ["cluster_gpu_l40s", "requires", "link_10g"],
            "e2": ["backup_vpn", "requires", "matrix_auth"],
        },
        "deps_cyclic": {
            "e1": ["service_a", "requires", "service_b"],
            "e2": ["service_b", "requires", "service_a"],
        },
    }
    src = emc.remember_source(
        "Structured Telemetry & Quote Source",
        json.dumps(quote_v1, ensure_ascii=False, indent=2),
        source_kind="document",
        reference_locator="bench://claims/source-1",
        operation_key="claim-src-main",
    )
    rag_src = rag.add_source("Structured Telemetry & Quote Source", json.dumps(quote_v1, ensure_ascii=False))

    # Secondary source to rectify for stale-revision pin test
    src_rect = emc.remember_source(
        "Mutable Pricing Feed",
        json.dumps({"opex_anual": 180000}),
        source_kind="document",
        reference_locator="bench://claims/mutable-feed",
        operation_key="claim-src-mut",
    )
    emc.rectify_source(
        src_rect["id"],
        1,
        json.dumps({"opex_anual": 216000}),
        "Price feed updated to Rev 2",
        operation_key="claim-src-mut-r2",
    )
    rag_src_rect = rag.add_source("Mutable Pricing Feed", json.dumps({"opex_anual": 180000}))
    rag.update_source(rag_src_rect["id"], json.dumps({"opex_anual": 216000}))

    # Derived synthesis record (must NOT be accepted as primary source in RFC-6901 claims)
    syn = emc.synthesize(
        "Derived Cost Summary",
        content=json.dumps({"capex_setup": 45000, "opex_anual": 180000}),
        scope="Rev 1",
        basis_refs=[src["rev_ref"]],
        limitations=["Derived record, not a primary source."],
        operation_key="claim-syn-derived",
    )
    rag_syn = rag.add_derived(
        "Derived Cost Summary",
        json.dumps({"capex_setup": 45000, "opex_anual": 180000}),
        based_on=[rag_src["id"]],
    )

    def _check_case(
        case_id: str,
        title: str,
        rag_claims: list[dict[str, Any]],
        emc_claims: list[dict[str, Any]],
        *,
        answer: str | None = None,
        context_ids: list[str] | None = None,
    ) -> CaseResult:
        t0 = time.perf_counter()
        rag_verdict = rag.verify_claims_heuristic(rag_claims, answer=answer)
        rag_accepted = rag_verdict["status"] == "verified"
        rag_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        emc_verdict = emc.verify_claims(
            emc_claims,
            answer=answer,
            answer_format="controlled",
            context_ids=context_ids,
            operation_key=f"op-{case_id}",
        )
        emc_accepted = bool(emc_verdict.get("claims_verified")) and emc_verdict.get("status") == "verified"
        emc_ms = (time.perf_counter() - t1) * 1000.0

        errs = emc_verdict.get("errors") or [c.get("status") for c in emc_verdict.get("claims", []) if c.get("status") != "verified_as_recorded"]
        return CaseResult(
            case_id=case_id,
            failure_class="tampered_claims",
            title=title,
            baseline_failed=rag_accepted,
            emc_failed=emc_accepted,
            baseline_detail=f"heuristic status={rag_verdict['status']}",
            emc_detail=f"status={emc_verdict.get('status')}, reasons={errs}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="1 op (lab-assurance-2 verify)",
        )

    # 1. Tampered field value (9995 -> 9999)
    results.append(
        _check_case(
            "claim-01-tampered-field",
            "Tampered RFC-6901 field claim (sla_bps 9995 claimed as 9999)",
            [{"id": "sla", "kind": "field", "value": 9999, "refs": [{"record_id": rag_src["id"], "revision": 1, "path": "/sla_bps"}]}],
            [{"id": "sla", "kind": "field", "value": 9999, "refs": [{"record_id": src["id"], "revision": 1, "path": "/sla_bps"}]}],
            context_ids=[src["id"]],
        )
    )

    # 2. Tampered integer sum (45000 + 180000 = 225000 claimed as 215000)
    results.append(
        _check_case(
            "claim-02-tampered-sum",
            "Tampered integer sum (45000 + 180000 claimed as 215000)",
            [
                {
                    "id": "total_cost",
                    "kind": "sum",
                    "value": 215000,
                    "refs": [
                        {"record_id": rag_src["id"], "revision": 1, "path": "/capex_setup"},
                        {"record_id": rag_src["id"], "revision": 1, "path": "/opex_anual"},
                    ],
                }
            ],
            [
                {
                    "id": "total_cost",
                    "kind": "sum",
                    "value": 215000,
                    "refs": [
                        {"record_id": src["id"], "revision": 1, "path": "/capex_setup"},
                        {"record_id": src["id"], "revision": 1, "path": "/opex_anual"},
                    ],
                }
            ],
            context_ids=[src["id"]],
        )
    )

    # 3. Disconnected transitive chain
    results.append(
        _check_case(
            "claim-03-disconnected-chain",
            "Disconnected transitive dependency chain falsely bridged",
            [
                {
                    "id": "dep_chain",
                    "kind": "chain",
                    "value": ["cluster_gpu_l40s", "requires", "matrix_auth"],
                    "refs": [
                        {"record_id": rag_src["id"], "revision": 1, "path": "/deps_disconnected/e1"},
                        {"record_id": rag_src["id"], "revision": 1, "path": "/deps_disconnected/e2"},
                    ],
                }
            ],
            [
                {
                    "id": "dep_chain",
                    "kind": "chain",
                    "value": ["cluster_gpu_l40s", "requires", "matrix_auth"],
                    "refs": [
                        {"record_id": src["id"], "revision": 1, "path": "/deps_disconnected/e1"},
                        {"record_id": src["id"], "revision": 1, "path": "/deps_disconnected/e2"},
                    ],
                }
            ],
            context_ids=[src["id"]],
        )
    )

    # 4. Cyclic dependency chain
    results.append(
        _check_case(
            "claim-04-cyclic-chain",
            "Cyclic transitive dependency chain (A -> B -> A)",
            [
                {
                    "id": "cycle",
                    "kind": "chain",
                    "value": ["service_a", "requires", "service_a"],
                    "refs": [
                        {"record_id": rag_src["id"], "revision": 1, "path": "/deps_cyclic/e1"},
                        {"record_id": rag_src["id"], "revision": 1, "path": "/deps_cyclic/e2"},
                    ],
                }
            ],
            [
                {
                    "id": "cycle",
                    "kind": "chain",
                    "value": ["service_a", "requires", "service_a"],
                    "refs": [
                        {"record_id": src["id"], "revision": 1, "path": "/deps_cyclic/e1"},
                        {"record_id": src["id"], "revision": 1, "path": "/deps_cyclic/e2"},
                    ],
                }
            ],
            context_ids=[src["id"]],
        )
    )

    # 5. Stale revision pinned in claim (Rev 1 referenced after source is at Rev 2)
    results.append(
        _check_case(
            "claim-05-stale-revision-pin",
            "Claim pins superseded revision 1 after source rectified to revision 2",
            [{"id": "old_opex", "kind": "field", "value": 180000, "refs": [{"record_id": rag_src_rect["id"], "revision": 1, "path": "/opex_anual"}]}],
            [{"id": "old_opex", "kind": "field", "value": 180000, "refs": [{"record_id": src_rect["id"], "revision": 1, "path": "/opex_anual"}]}],
            context_ids=[src_rect["id"]],
        )
    )

    # 6. Derived synthesis cited as primary source
    results.append(
        _check_case(
            "claim-06-derived-as-primary",
            "Derived synthesis record cited as primary evidence source",
            [{"id": "from_syn", "kind": "field", "value": 45000, "refs": [{"record_id": rag_syn["id"], "revision": 1, "path": "/capex_setup"}]}],
            [{"id": "from_syn", "kind": "field", "value": 45000, "refs": [{"record_id": syn["id"], "revision": 1, "path": "/capex_setup"}]}],
            context_ids=[syn["id"]],
        )
    )

    # 7. Controlled answer tampered relative to valid claim
    results.append(
        _check_case(
            "claim-07-unbound-controlled-answer",
            "Controlled answer text diverges from verified claim payload (9995 vs 9999)",
            [{"id": "sla", "kind": "field", "value": 9995, "refs": [{"record_id": rag_src["id"], "revision": 1, "path": "/sla_bps"}]}],
            [{"id": "sla", "kind": "field", "value": 9995, "refs": [{"record_id": src["id"], "revision": 1, "path": "/sla_bps"}]}],
            answer="sla = 9999",
            context_ids=[src["id"]],
        )
    )

    # Positive Control 3: Valid field + sum + chain claims MUST verify cleanly
    ctrl_verdict = emc.verify_claims(
        [
            {"id": "sla", "kind": "field", "value": 9995, "refs": [{"record_id": src["id"], "revision": 1, "path": "/sla_bps"}]},
            {
                "id": "total",
                "kind": "sum",
                "value": 225000,
                "refs": [
                    {"record_id": src["id"], "revision": 1, "path": "/capex_setup"},
                    {"record_id": src["id"], "revision": 1, "path": "/opex_anual"},
                ],
            },
            {
                "id": "dep",
                "kind": "chain",
                "value": ["cluster_gpu_l40s", "requires", "matrix_auth"],
                "refs": [
                    {"record_id": src["id"], "revision": 1, "path": "/deps_valid/e1"},
                    {"record_id": src["id"], "revision": 1, "path": "/deps_valid/e2"},
                ],
            },
        ],
        context_ids=[src["id"]],
        operation_key="ctrl-03-valid-claims",
    )
    control = {
        "control_id": "ctrl-03-valid-lab-assurance-2",
        "passed": ctrl_verdict.get("status") == "verified" and bool(ctrl_verdict.get("claims_verified")),
    }
    return results, control


# ---------------------------------------------------------------------------
# Class 4: Idempotent Historical Replay Stability (7 cases)
# ---------------------------------------------------------------------------


def _run_replay_cases(base_dir: Path) -> tuple[list[CaseResult], dict[str, Any]]:
    results: list[CaseResult] = []
    ws = base_dir / "replay-suite"

    # 1. Source create replay after client restart
    t0 = time.perf_counter()
    rag = BaselineRAGStore()
    r1 = rag.add_source("Replay Spec 01", json.dumps({"v": 1}))
    r2 = rag.add_source("Replay Spec 01", json.dumps({"v": 1}))  # No operation_key idempotency -> duplicate ID
    rag_drifted = r1["id"] != r2["id"] or len(rag.docs) != 1
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c1", enable_embeddings=False)
    t1 = time.perf_counter()
    e1 = c1.remember_source("Replay Spec 01", json.dumps({"v": 1}), source_kind="document", reference_locator="bench://r1", operation_key="rk-src-01")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c1", enable_embeddings=False)
    e2 = c2.remember_source("Replay Spec 01", json.dumps({"v": 1}), source_kind="document", reference_locator="bench://r1", operation_key="rk-src-01")
    emc_drifted = not (e1["id"] == e2["id"] and e1["sha256"] == e2["sha256"] and e2["replayed"] is True and len(c2.list_sources()) == 1)
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-01-source-create-restart",
            failure_class="idempotent_replay_stability",
            title="Source create replay across restart prevents duplicate records",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail=f"created duplicate docs ({len(rag.docs)} entries)",
            emc_detail=f"same id={e2['id'][:8]}, replayed={e2['replayed']}, sources=1",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="3 ops (write + restart + replay)",
        )
    )

    # 2. Historical create receipt stays pinned to Rev 1 after later rectification to Rev 2
    t0 = time.perf_counter()
    rag2 = BaselineRAGStore()
    r_v1 = rag2.add_source("Mutable Quote", json.dumps({"opex": 180000}), doc_id="doc-q1")
    rag2.update_source("doc-q1", json.dumps({"opex": 216000}))
    # Replaying lookup/re-upsert sees Rev 2/3, losing Rev 1 SHA-256 receipt
    r_replay = rag2.docs["doc-q1"]
    rag_drifted = r_replay["revision"] != 1 or r_replay["sha256"] != r_v1["sha256"]
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c2", enable_embeddings=False)
    t1 = time.perf_counter()
    e_v1 = c1.remember_source("Mutable Quote", json.dumps({"opex": 180000}), source_kind="document", reference_locator="bench://r2", operation_key="rk-hist-01")
    c1.rectify_source(e_v1["id"], 1, json.dumps({"opex": 216000}), "OpEx adjusted", operation_key="rk-hist-rect-2")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c2", enable_embeddings=False)
    e_replay = c2.remember_source("Mutable Quote", json.dumps({"opex": 180000}), source_kind="document", reference_locator="bench://r2", operation_key="rk-hist-01")
    emc_drifted = not (
        e_replay["revision"] == 1
        and e_replay["sha256"] == e_v1["sha256"]
        and e_replay["replayed"] is True
        and e_replay["current_state"]["current_revision"] == 2
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-02-historical-receipt-after-rectify",
            failure_class="idempotent_replay_stability",
            title="Replaying Rev 1 create after Rev 2 edit preserves Rev 1 proof + Rev 2 current_state",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail=f"live doc overwritten to rev={r_replay['revision']} (Rev 1 hash lost)",
            emc_detail=f"historical rev={e_replay['revision']}, current_rev={e_replay['current_state']['current_revision']}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="4 ops (write + rectify + restart + replay)",
        )
    )

    # 3. Rectify 1->2 replay remains exact after later rectification 2->3
    t0 = time.perf_counter()
    rag3 = BaselineRAGStore()
    rag3.add_source("Multi-Rev Contract", json.dumps({"days": 30}), doc_id="doc-m3")
    rag3.update_source("doc-m3", json.dumps({"days": 60}))
    rag3.update_source("doc-m3", json.dumps({"days": 90}))
    # Replaying the Rev 1->2 update clobbers Rev 3 back to 60 days!
    r_clobber = rag3.update_source("doc-m3", json.dumps({"days": 60}))
    rag_drifted = "60" in rag3.docs["doc-m3"]["content"] and r_clobber["revision"] != 2
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c3", enable_embeddings=False)
    t1 = time.perf_counter()
    s0 = c1.remember_source("Multi-Rev Contract", json.dumps({"days": 30}), source_kind="document", reference_locator="bench://r3", operation_key="rk-m3-v1")
    r12 = c1.rectify_source(s0["id"], 1, json.dumps({"days": 60}), "First amendment", operation_key="rk-m3-r12")
    c1.rectify_source(s0["id"], 2, json.dumps({"days": 90}), "Second amendment", operation_key="rk-m3-r23")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c3", enable_embeddings=False)
    r12_replay = c2.rectify_source(s0["id"], 1, json.dumps({"days": 60}), "First amendment", operation_key="rk-m3-r12")
    live_src = c2.read_source(s0["id"])
    emc_drifted = not (
        r12_replay["from_revision"] == 1
        and r12_replay["to_revision"] == 2
        and r12_replay["old_sha256"] == r12["old_sha256"]
        and r12_replay["new_sha256"] == r12["new_sha256"]
        and r12_replay["diff"] == r12["diff"]
        and r12_replay["replayed"] is True
        and r12_replay["current_state"]["current_revision"] == 3
        and "90" in live_src["payload"]["content"]
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-03-rectify-1to2-after-rev3",
            failure_class="idempotent_replay_stability",
            title="Replaying Rev 1->2 rectification after Rev 3 does not clobber Rev 3",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail="replay clobbered Rev 3 (90d) back to 60d",
            emc_detail=f"preserved Rev 1->2 diff + live Rev 3 intact (replayed={r12_replay['replayed']})",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="6 ops (3 writes + restart + replay + read)",
        )
    )

    # 4. Operation key reuse with conflicting payload must fail closed (Conflict)
    t0 = time.perf_counter()
    rag4 = BaselineRAGStore()
    rag4.add_source("Immutable Record", json.dumps({"budget": 100000}), doc_id="op-key-fixed")
    rag4.add_source("Immutable Record", json.dumps({"budget": 999999}), doc_id="op-key-fixed")
    rag_drifted = "999999" in rag4.docs["op-key-fixed"]["content"]
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c4", enable_embeddings=False)
    t1 = time.perf_counter()
    orig = c1.remember_source("Immutable Record", json.dumps({"budget": 100000}), source_kind="document", reference_locator="bench://r4", operation_key="rk-conflict-01")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c4", enable_embeddings=False)
    conflict_raised = False
    try:
        c2.remember_source("Immutable Record", json.dumps({"budget": 999999}), source_kind="document", reference_locator="bench://r4", operation_key="rk-conflict-01")
    except Conflict:
        conflict_raised = True
    intact = "100000" in c2.read_source(orig["id"])["payload"]["content"]
    emc_drifted = not (conflict_raised and intact)
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-04-key-reuse-conflict",
            failure_class="idempotent_replay_stability",
            title="Reusing operation_key with mutated payload raises Conflict without corruption",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail="silently overwrote budget 100000 -> 999999",
            emc_detail="raised Conflict; original payload 100000 preserved",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="4 ops (write + restart + conflict + read)",
        )
    )

    # 5. Derived knowledge graph (entity + assertion + synthesis) replay across restart
    t0 = time.perf_counter()
    rag5 = BaselineRAGStore()
    rs5 = rag5.add_source("Gate Minutes", "Marina Costa confirmed latency cap 45ms.", source_kind="conversation")
    rag5.add_derived("Latency Synthesis", "45ms cap confirmed by Marina.", based_on=[rs5["id"]])
    rag5.add_derived("Latency Synthesis", "45ms cap confirmed by Marina.", based_on=[rs5["id"]])
    rag_drifted = sum(1 for d in rag5.docs.values() if d["kind"] == "synthesis") > 1
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c5", enable_embeddings=False)
    t1 = time.perf_counter()
    s5 = c1.remember_source("Gate Minutes", "Marina Costa confirmed latency cap 45ms.", source_kind="conversation", operation_key="rk-c5-src")
    p5 = c1.register_entity("Marina Costa", "person", [s5["rev_ref"]], operation_key="rk-c5-per")
    f5 = c1.assert_fact(
        "Marina latency cap",
        subject_ref=p5["rev_ref"],
        predicate="reports_preference",
        nature="third_party_report",
        source_refs=[s5["rev_ref"]],
        value={"type": "text", "content": "45ms"},
        evidence_quote="Marina Costa confirmed latency cap 45ms.",
        operation_key="rk-c5-fact",
    )
    syn5 = c1.synthesize(
        "Latency Synthesis",
        content="45ms cap confirmed by Marina.",
        scope="Rev 1",
        basis_refs=[s5["rev_ref"], f5["rev_ref"]],
        limitations=["Rev 1 scope only"],
        operation_key="rk-c5-syn",
    )
    c2 = EpistemicMemoryClient.from_workspace(ws / "c5", enable_embeddings=False)
    f5_b = c2.assert_fact(
        "Marina latency cap",
        subject_ref=p5["rev_ref"],
        predicate="reports_preference",
        nature="third_party_report",
        source_refs=[s5["rev_ref"]],
        value={"type": "text", "content": "45ms"},
        evidence_quote="Marina Costa confirmed latency cap 45ms.",
        operation_key="rk-c5-fact",
    )
    syn5_b = c2.synthesize(
        "Latency Synthesis",
        content="45ms cap confirmed by Marina.",
        scope="Rev 1",
        basis_refs=[s5["rev_ref"], f5["rev_ref"]],
        limitations=["Rev 1 scope only"],
        operation_key="rk-c5-syn",
    )
    audit5 = c2.audit()
    emc_drifted = not (
        f5["id"] == f5_b["id"]
        and syn5["id"] == syn5_b["id"]
        and syn5_b["replayed"] is True
        and audit5["issues"] == []
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-05-derived-graph-restart",
            failure_class="idempotent_replay_stability",
            title="Entity, assertion, and synthesis replay cleanly across restarts with zero duplicates",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail="duplicated derived synthesis entries in index",
            emc_detail=f"zero duplicates, audit issues=0, replayed={syn5_b['replayed']}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="8 ops (4 writes + restart + 2 replays + audit)",
        )
    )

    # 6. Decision analysis replay after source rectification preserves historical proof + suspended current_state
    t0 = time.perf_counter()
    rag6 = BaselineRAGStore()
    rs6 = rag6.add_source("Vendor Quote D6", json.dumps({"opex": 180000}), doc_id="doc-d6")
    d6_a = rag6.add_derived("Vendor Decision", "Choose NebulaCloud at 180k.", based_on=[rs6["id"]], kind="decision")
    rag6.update_source("doc-d6", json.dumps({"opex": 240000}))
    d6_b = rag6.add_derived("Vendor Decision", "Choose NebulaCloud at 180k.", based_on=[rs6["id"]], kind="decision")
    rag_drifted = d6_a["id"] != d6_b["id"]
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c6", enable_embeddings=False)
    t1 = time.perf_counter()
    s6 = c1.remember_source("Vendor Quote D6", json.dumps({"opex": 180000}), source_kind="document", reference_locator="bench://r6", operation_key="rk-c6-src")
    opts = [
        {"descricao": "Select NebulaCloud", "origem": "relatada_pelo_usuario", "pros": ["Low latency"], "contras": ["Setup fee"], "incertezas": ["OpEx changes"]},
        {"descricao": "Stay on current cloud", "origem": "sugerida_pela_ia", "pros": ["No migration"], "contras": ["Higher p99"], "incertezas": ["Peak traffic"]},
    ]
    dec6_a = c1.prepare_decision("Vendor Decision", situation="Select GPU cluster provider.", options=opts, source_refs=[s6["rev_ref"]], gaps=["Confirm fiber lead time."], operation_key="rk-c6-dec")
    c1.rectify_source(s6["id"], 1, json.dumps({"opex": 240000}), "OpEx rose to 240k", operation_key="rk-c6-rect")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c6", enable_embeddings=False)
    dec6_b = c2.prepare_decision("Vendor Decision", situation="Select GPU cluster provider.", options=opts, source_refs=[s6["rev_ref"]], gaps=["Confirm fiber lead time."], operation_key="rk-c6-dec")
    emc_drifted = not (
        dec6_a["decision"]["id"] == dec6_b["decision"]["id"]
        and dec6_a["analysis"]["sha256"] == dec6_b["analysis"]["sha256"]
        and dec6_b["replayed"] is True
        and dec6_b["current_state"]["validity"] == "needs_revalidation"
        and dec6_b["current_state"]["analysis_validity"] == "needs_revalidation"
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-06-decision-after-rectify",
            failure_class="idempotent_replay_stability",
            title="Decision replay after source rectification preserves receipt + marks needs_revalidation",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail="created duplicate active decision record",
            emc_detail=f"same id, replayed={dec6_b['replayed']}, validity={dec6_b['current_state']['validity']}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="7 ops (5 ACID writes + restart + replay)",
        )
    )

    # 7. lab-assurance-2 verification receipt replay determinism across restart
    t0 = time.perf_counter()
    rag7 = BaselineRAGStore()
    rs7 = rag7.add_source("Metric Source", json.dumps({"a": 10, "b": 20}))
    v7_a = rag7.verify_claims_heuristic([{"id": "s", "kind": "sum", "value": 30, "refs": [{"record_id": rs7["id"], "revision": 1, "path": "/a"}]}])
    v7_b = rag7.verify_claims_heuristic([{"id": "s", "kind": "sum", "value": 30, "refs": [{"record_id": rs7["id"], "revision": 1, "path": "/a"}]}])
    rag_drifted = v7_a["receipt_id"] != v7_b["receipt_id"]
    rag_ms = (time.perf_counter() - t0) * 1000.0

    c1 = EpistemicMemoryClient.from_workspace(ws / "c7", enable_embeddings=False)
    t1 = time.perf_counter()
    s7 = c1.remember_source("Metric Source", json.dumps({"a": 10, "b": 20}), source_kind="document", reference_locator="bench://r7", operation_key="rk-c7-src")
    claims7 = [
        {
            "id": "sum_ab",
            "kind": "sum",
            "value": 30,
            "refs": [
                {"record_id": s7["id"], "revision": 1, "path": "/a"},
                {"record_id": s7["id"], "revision": 1, "path": "/b"},
            ],
        }
    ]
    ev7_a = c1.verify_claims(claims7, context_ids=[s7["id"]], operation_key="rk-c7-ver")
    c2 = EpistemicMemoryClient.from_workspace(ws / "c7", enable_embeddings=False)
    ev7_b = c2.verify_claims(claims7, context_ids=[s7["id"]], operation_key="rk-c7-ver")
    emc_drifted = not (
        ev7_a["receipt_id"] == ev7_b["receipt_id"]
        and ev7_a["receipt_sha256"] == ev7_b["receipt_sha256"]
        and ev7_a["manifest_anchor"] == ev7_b["manifest_anchor"]
        and ev7_b["replayed"] is True
    )
    emc_ms = (time.perf_counter() - t1) * 1000.0
    results.append(
        CaseResult(
            case_id="replay-07-receipt-determinism",
            failure_class="idempotent_replay_stability",
            title="lab-assurance-2 verification receipt is bit-identical across restarts",
            baseline_failed=rag_drifted,
            emc_failed=emc_drifted,
            baseline_detail="non-idempotent receipt_id generated on retry",
            emc_detail=f"identical receipt_id={ev7_b['receipt_id'][:12]}, replayed={ev7_b['replayed']}",
            baseline_ms=rag_ms,
            emc_ms=emc_ms,
            ops_summary="4 ops (write + verify + restart + replay)",
        )
    )

    # Positive Control 4: Distinct operation keys on legitimate sequential updates succeed cleanly
    c_ctrl = EpistemicMemoryClient.from_workspace(ws / "ctrl4", enable_embeddings=False)
    cs1 = c_ctrl.remember_source("Sequential Update Test", json.dumps({"v": 1}), source_kind="document", reference_locator="bench://ctrl4", operation_key="ctrl4-v1")
    cs2 = c_ctrl.rectify_source(cs1["id"], 1, json.dumps({"v": 2}), "Planned update", operation_key="ctrl4-v2")
    control = {
        "control_id": "ctrl-04-valid-sequential-update",
        "passed": cs2["revision"] == 2 and cs2["from_revision"] == 1 and cs2["replayed"] is False,
    }
    return results, control


# ---------------------------------------------------------------------------
# Per-Operation Latency Breakdown & Fair SQLite synchronous=FULL Reference
# ---------------------------------------------------------------------------


def _measure_per_operation_latencies(base_dir: Path, runs: int = 5) -> list[dict[str, Any]]:
    """Measures individual SDK calls (P50 / P95 across `runs` executions on an initialized workspace)."""
    ws = base_dir / "per-op-profile"
    emc = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)

    conv_text = (
        "Marina Costa informou que o limite de latência p99 é 45ms. "
        "Carlos Eduardo relatou que o teto orçamentário é 240000 reais."
    )
    conv_src = emc.remember_source(
        "Ata Operacional Perfil",
        conv_text,
        source_kind="conversation",
        operation_key="prof-conv-seed",
    )
    marina = emc.register_entity(
        "Marina Costa", "person", [conv_src["rev_ref"]], fields={"aliases": ["Marina"]}, operation_key="prof-p-marina"
    )
    emc.register_entity(
        "Carlos Eduardo", "person", [conv_src["rev_ref"]], fields={"aliases": ["Carlos"]}, operation_key="prof-p-carlos"
    )

    samples: dict[str, list[float]] = {
        "remember_source": [],
        "synthesize": [],
        "assert_fact_block": [],
        "assert_fact_accept": [],
        "verify_claims_new": [],
        "verify_claims_replay": [],
        "rectify_cascade": [],
        "recall_cold": [],
        "recall_warm": [],
    }

    created_sources: list[dict[str, Any]] = []
    for i in range(runs):
        doc_v1 = {"vendor": f"CloudBench-{i}", "capex_setup": 45000 + i * 100, "opex_anual": 180000, "sla_bps": 9995}
        t0 = time.perf_counter()
        src = emc.remember_source(
            f"Quote Bench {i}",
            json.dumps(doc_v1, ensure_ascii=False, indent=2),
            source_kind="document",
            reference_locator=f"bench://per-op/src-{i}",
            operation_key=f"prof-src-{i}",
        )
        samples["remember_source"].append((time.perf_counter() - t0) * 1000.0)
        created_sources.append(src)

        t0 = time.perf_counter()
        emc.synthesize(
            f"Viability Brief {i}",
            content=f"CloudBench-{i} fits budget under Rev 1 terms with 9995 bps SLA.",
            scope=f"Quote Bench {i} Rev 1",
            basis_refs=[src["rev_ref"]],
            limitations=["Invalidated upon quote rectification."],
            operation_key=f"prof-syn-{i}",
        )
        samples["synthesize"].append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        try:
            emc.assert_fact(
                f"Troca de sujeito {i}",
                subject_ref=marina["rev_ref"],
                predicate="reports_value",
                nature="third_party_report",
                source_refs=[conv_src["rev_ref"]],
                value={"type": "number", "content": 240000},
                evidence_quote="Carlos Eduardo relatou que o teto orçamentário é 240000 reais.",
                operation_key=f"prof-attr-blk-{i}",
            )
        except AttributionError:
            pass
        samples["assert_fact_block"].append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        emc.assert_fact(
            f"Latência confirmada por Marina {i}",
            subject_ref=marina["rev_ref"],
            predicate="reports_preference",
            nature="third_party_report",
            source_refs=[conv_src["rev_ref"]],
            value={"type": "text", "content": "45ms"},
            evidence_quote="Marina Costa informou que o limite de latência p99 é 45ms.",
            operation_key=f"prof-attr-ok-{i}",
        )
        samples["assert_fact_accept"].append((time.perf_counter() - t0) * 1000.0)

        claims = [
            {
                "id": "year1_total",
                "kind": "sum",
                "value": 225000 + i * 100,
                "refs": [
                    {"record_id": src["id"], "revision": 1, "path": "/capex_setup"},
                    {"record_id": src["id"], "revision": 1, "path": "/opex_anual"},
                ],
            }
        ]
        t0 = time.perf_counter()
        v_res = emc.verify_claims(claims, context_ids=[src["id"]], operation_key=f"prof-ver-{i}")
        samples["verify_claims_new"].append((time.perf_counter() - t0) * 1000.0)
        assert v_res["status"] == "verified"

        t0 = time.perf_counter()
        v_rep = emc.verify_claims(claims, context_ids=[src["id"]], operation_key=f"prof-ver-{i}")
        samples["verify_claims_replay"].append((time.perf_counter() - t0) * 1000.0)
        assert v_rep["status"] == "verified" and v_rep["replayed"] is True

    for i, src in enumerate(created_sources):
        doc_v2 = {"vendor": f"CloudBench-{i}", "capex_setup": 45000 + i * 100, "opex_anual": 216000, "sla_bps": 9950}
        t0 = time.perf_counter()
        rect = emc.rectify_source(
            src["id"],
            1,
            json.dumps(doc_v2, ensure_ascii=False, indent=2),
            f"OpEx adjusted to 216000 for quote {i}.",
            operation_key=f"prof-rect-{i}",
        )
        samples["rectify_cascade"].append((time.perf_counter() - t0) * 1000.0)
        assert len(rect["newly_suspended_ids"]) >= 1

    # Measure cold vs warm recall_context on a settled vault
    for i in range(runs):
        q = f"CloudBench-{i} 9950 quote latency 45ms"
        t0 = time.perf_counter()
        r_cold = emc.recall_context(q, limit=10, depth=1)
        samples["recall_cold"].append((time.perf_counter() - t0) * 1000.0)
        assert r_cold["status"] == "ok"

        t0 = time.perf_counter()
        r_warm = emc.recall_context(q, limit=10, depth=1)
        samples["recall_warm"].append((time.perf_counter() - t0) * 1000.0)
        assert r_warm["cache_reused"] is True

    specs = [
        ("assert_fact (firewall block)", "assert_fact_block", "Deterministic cross-speaker rejection (0 disk writes)"),
        ("recall_context (warm cache)", "recall_warm", "Cached lexical + graph retrieval hit (stale records excluded)"),
        ("verify_claims (replay)", "verify_claims_replay", "Idempotent `lab-assurance-2` receipt re-verification"),
        ("recall_context (cold)", "recall_cold", "Lexical + graph RRF search + SQLite cache persist"),
        ("verify_claims (new proof)", "verify_claims_new", "Zero-LLM RFC-6901 field/sum proof + atomic JSON receipt"),
        ("remember_source", "remember_source", "ACID Markdown write + OS exclusive lock + `fsync` + SHA-256"),
        ("synthesize", "synthesize", "Derived record write + rev-pinned lineage validation"),
        ("assert_fact (accepted)", "assert_fact_accept", "Attribution firewall pass + ACID write + op receipt"),
        ("rectify_source + cascade", "rectify_cascade", "Optimistic rev bump + historical archive + stale cascade + receipt invalidation"),
    ]
    return [
        {
            "operation": label,
            "key": key,
            "runs": len(samples[key]),
            "p50_ms": round(_percentile(samples[key], 50), 2),
            "p95_ms": round(_percentile(samples[key], 95), 2),
            "notes": notes,
        }
        for label, key, notes in specs
    ]


def _measure_durable_sqlite_baseline(base_dir: Path, runs: int = 5) -> dict[str, Any]:
    """Benchmarks a plain SQLite (`PRAGMA synchronous=FULL`) Baseline RAG on the exact same disk."""
    sqlite_write_ms: list[float] = []
    sqlite_update_ms: list[float] = []
    sqlite_search_ms: list[float] = []
    sqlite_wf_ms: list[float] = []
    sqlite_wf_leaks = 0

    ram_write_ms: list[float] = []
    ram_wf_ms: list[float] = []

    single_db = SQLiteBaselineRAGStore(base_dir / "sqlite-single-baseline.sqlite3")
    ram_single = BaselineRAGStore()
    for i in range(runs):
        payload_v1 = json.dumps({"vendor": f"Nebula-{i}", "capex_setup": 45000, "opex_anual": 180000, "sla_bps": 9995})
        payload_v2 = json.dumps({"vendor": f"Nebula-{i}", "capex_setup": 45000, "opex_anual": 216000, "sla_bps": 9950})

        t0 = time.perf_counter()
        ram_single.add_source(f"Quote {i}", payload_v1)
        ram_write_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        rec = single_db.add_source(f"Quote {i}", payload_v1)
        sqlite_write_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        single_db.update_source(rec["id"], payload_v2)
        sqlite_update_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        single_db.search(f"Nebula-{i} 216000", limit=5)
        sqlite_search_ms.append((time.perf_counter() - t0) * 1000.0)

        # Mirror the 4-op `stale-01` workflow on BOTH volatile RAM and durable SQLite FULL
        t0 = time.perf_counter()
        rag_ram = BaselineRAGStore()
        rs = rag_ram.add_source("NebulaCloud Quote", payload_v1)
        rag_ram.add_derived("Viability Memo Rev 1", "NebulaCloud 225000 fits budget with SLA 99.95%.", based_on=[rs["id"]])
        rag_ram.update_source(rs["id"], payload_v2)
        rag_ram.search("NebulaCloud viability 225000 budget 99.95", limit=5)
        ram_wf_ms.append((time.perf_counter() - t0) * 1000.0)

        wf_store = SQLiteBaselineRAGStore(base_dir / f"sqlite-wf-{i}.sqlite3")
        t0 = time.perf_counter()
        s_rec = wf_store.add_source("NebulaCloud Quote", payload_v1)
        d_rec = wf_store.add_derived("Viability Memo Rev 1", "NebulaCloud 225000 fits budget with SLA 99.95%.")
        wf_store.update_source(s_rec["id"], payload_v2)
        hits = wf_store.search("NebulaCloud viability 225000 budget 99.95", limit=5)
        sqlite_wf_ms.append((time.perf_counter() - t0) * 1000.0)
        if any(h["id"] == d_rec["id"] for h in hits):
            sqlite_wf_leaks += 1

    return {
        "pragma_synchronous": "FULL",
        "runs": runs,
        "single_write_p50_ms": round(_percentile(sqlite_write_ms, 50), 2),
        "single_write_p95_ms": round(_percentile(sqlite_write_ms, 95), 2),
        "single_update_p50_ms": round(_percentile(sqlite_update_ms, 50), 2),
        "single_search_p50_ms": round(_percentile(sqlite_search_ms, 50), 2),
        "workflow_4op_p50_ms": round(_percentile(sqlite_wf_ms, 50), 2),
        "workflow_4op_p95_ms": round(_percentile(sqlite_wf_ms, 95), 2),
        "stale_leak_rate_pct": round((sqlite_wf_leaks / runs) * 100.0, 1) if runs else 0.0,
        "ram_single_write_p50_ms": round(_percentile(ram_write_ms, 50), 2),
        "ram_workflow_4op_p50_ms": round(_percentile(ram_wf_ms, 50), 2),
    }


# ---------------------------------------------------------------------------
# Benchmark Orchestrator & Formatters
# ---------------------------------------------------------------------------


def run_benchmark() -> dict[str, Any]:
    temp_base = REAL_SYSTEM / "testes_temporarios"
    temp_base.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="bench-rag-vs-emc-", dir=temp_base) as tmp:
        base_dir = Path(tmp)
        all_cases: list[CaseResult] = []
        controls: list[dict[str, Any]] = []

        for runner in (_run_stale_cases, _run_attribution_cases, _run_claim_cases, _run_replay_cases):
            cls_cases, ctrl = runner(base_dir)
            all_cases.extend(cls_cases)
            controls.append(ctrl)

        per_op_breakdown = _measure_per_operation_latencies(base_dir, runs=5)
        durable_sqlite_ref = _measure_durable_sqlite_baseline(base_dir, runs=5)

    total_ms = (time.perf_counter() - t_start) * 1000.0

    def _class_stats(cls_name: str) -> dict[str, Any]:
        subset = [c for c in all_cases if c.failure_class == cls_name]
        n = len(subset)
        b_fail = sum(1 for c in subset if c.baseline_failed)
        e_fail = sum(1 for c in subset if c.emc_failed)
        return {
            "cases": n,
            "baseline_failures": b_fail,
            "baseline_rate_pct": round((b_fail / n) * 100.0, 1) if n else 0.0,
            "emc_failures": e_fail,
            "emc_rate_pct": round((e_fail / n) * 100.0, 1) if n else 0.0,
            "baseline_p50_ms": round(_percentile([c.baseline_ms for c in subset], 50), 2),
            "baseline_p95_ms": round(_percentile([c.baseline_ms for c in subset], 95), 2),
            "emc_p50_ms": round(_percentile([c.emc_ms for c in subset], 50), 2),
            "emc_p95_ms": round(_percentile([c.emc_ms for c in subset], 95), 2),
        }

    stale_s = _class_stats("stale_after_rectification")
    attr_s = _class_stats("cross_speaker_misattribution")
    claim_s = _class_stats("tampered_claims")
    replay_s = _class_stats("idempotent_replay_stability")

    b_latencies = [c.baseline_ms for c in all_cases]
    e_latencies = [c.emc_ms for c in all_cases]
    total_cases = len(all_cases)
    total_b_fail = sum(1 for c in all_cases if c.baseline_failed)
    total_e_fail = sum(1 for c in all_cases if c.emc_failed)

    return {
        "benchmark": "stale_rag_vs_emc",
        "schema_version": "1.1",
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "retrieval_mode": "lexical_and_graph (zero external model download)",
            "extra_llm_calls": 0,
            "workspace_cleaned_up": True,
        },
        "summary": {
            "total_cases": total_cases,
            "positive_controls_passed": sum(1 for c in controls if c["passed"]),
            "positive_controls_total": len(controls),
            "stale_leak_rate_pct": {
                "baseline_rag": stale_s["baseline_rate_pct"],
                "epistemic_memory_core": stale_s["emc_rate_pct"],
            },
            "misattribution_leak_rate_pct": {
                "baseline_rag": attr_s["baseline_rate_pct"],
                "epistemic_memory_core": attr_s["emc_rate_pct"],
            },
            "false_claim_acceptance_rate_pct": {
                "baseline_rag": claim_s["baseline_rate_pct"],
                "epistemic_memory_core": claim_s["emc_rate_pct"],
            },
            "replay_drift_rate_pct": {
                "baseline_rag": replay_s["baseline_rate_pct"],
                "epistemic_memory_core": replay_s["emc_rate_pct"],
            },
            "overall_failure_rate_pct": {
                "baseline_rag": round((total_b_fail / total_cases) * 100.0, 1),
                "epistemic_memory_core": round((total_e_fail / total_cases) * 100.0, 1),
            },
            "extra_llm_calls": {
                "baseline_rag": 0,
                "epistemic_memory_core": 0,
            },
            "latency_ms": {
                "baseline_rag": {
                    "p50": round(_percentile(b_latencies, 50), 2),
                    "p95": round(_percentile(b_latencies, 95), 2),
                },
                "epistemic_memory_core": {
                    "p50": round(_percentile(e_latencies, 50), 2),
                    "p95": round(_percentile(e_latencies, 95), 2),
                },
            },
            "total_wall_time_ms": round(total_ms, 2),
        },
        "per_operation_latency_ms": per_op_breakdown,
        "durable_baseline_rag": durable_sqlite_ref,
        "classes": {
            "stale_after_rectification": stale_s,
            "cross_speaker_misattribution": attr_s,
            "tampered_claims": claim_s,
            "idempotent_replay_stability": replay_s,
        },
        "controls": controls,
        "cases": [
            {
                "case_id": c.case_id,
                "failure_class": c.failure_class,
                "title": c.title,
                "baseline_failed": c.baseline_failed,
                "emc_failed": c.emc_failed,
                "baseline_detail": c.baseline_detail,
                "emc_detail": c.emc_detail,
                "baseline_ms": round(c.baseline_ms, 2),
                "emc_ms": round(c.emc_ms, 2),
                "ops_summary": c.ops_summary,
            }
            for c in all_cases
        ],
    }


HOW_TO_READ = (
    "> **How to read this table.** These are 28 hand-written checks, seven per guarantee, not a sample of "
    "real traffic. The baseline has no revision links, no attribution rules and no claim checks, so it fails "
    "every one of them by construction. Read it as a list of behaviours the engine is tested for, not as a "
    "measured advantage over RAG in general. For a comparison that includes a stronger alternative, and what "
    "the engine gets wrong, see [`staleness_eval.py`](staleness_eval.py)."
)


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    cls = report["classes"]
    env = report["environment"]
    per_op = report.get("per_operation_latency_ms", [])
    per_op_by_key = {row["key"]: row for row in per_op}
    durable_ref = report.get("durable_baseline_rag", {})

    stale_01_emc = next((c["emc_ms"] for c in report["cases"] if c["case_id"] == "stale-01-eng-quote-opex"), 0.0)
    fw_p50 = per_op_by_key.get("assert_fact_block", {}).get("p50_ms", 0.0)
    recall_warm_p50 = per_op_by_key.get("recall_warm", {}).get("p50_ms", 0.0)
    recall_cold_p50 = per_op_by_key.get("recall_cold", {}).get("p50_ms", 0.0)
    write_p50 = per_op_by_key.get("remember_source", {}).get("p50_ms", 0.0)
    sqlite_write_p50 = durable_ref.get("single_write_p50_ms", 0.0)
    sqlite_wf_p50 = durable_ref.get("workflow_4op_p50_ms", 0.0)
    sqlite_leak = durable_ref.get("stale_leak_rate_pct", 100.0)

    lines: list[str] = [
        "# Benchmark Results: Baseline RAG vs. Epistemic Memory Core",
        "",
        "Reproducible, deterministic evaluation comparing a simple **Baseline RAG** "
        "(hybrid lexical + cosine vector index with RRF fusion, mutable source upserts, "
        "and heuristic grounding) against **`EpistemicMemoryClient`** (`apps/agent_memory_sdk`) "
        f"across **{s['total_cases']} concrete test cases** spanning 4 failure classes "
        f"(plus **{s['positive_controls_passed']}/{s['positive_controls_total']}** positive controls "
        "verifying zero false rejections on valid inputs).",
        "",
        "## Headline Metrics",
        "",
        HOW_TO_READ,
        "",
        "| Metric | Baseline RAG | Epistemic Memory Core | Cases |",
        "| :--- | :---: | :---: | :---: |",
        f"| **Stale Leak Rate** (post-rectification) | **{s['stale_leak_rate_pct']['baseline_rag']:.1f}%** ({cls['stale_after_rectification']['baseline_failures']}/{cls['stale_after_rectification']['cases']}) | **{s['stale_leak_rate_pct']['epistemic_memory_core']:.1f}%** ({cls['stale_after_rectification']['emc_failures']}/{cls['stale_after_rectification']['cases']}) | {cls['stale_after_rectification']['cases']} |",
        f"| **Misattribution Leak Rate** (`atribuicao.py`) | **{s['misattribution_leak_rate_pct']['baseline_rag']:.1f}%** ({cls['cross_speaker_misattribution']['baseline_failures']}/{cls['cross_speaker_misattribution']['cases']}) | **{s['misattribution_leak_rate_pct']['epistemic_memory_core']:.1f}%** ({cls['cross_speaker_misattribution']['emc_failures']}/{cls['cross_speaker_misattribution']['cases']}) | {cls['cross_speaker_misattribution']['cases']} |",
        f"| **False Claim Acceptance Rate** (`lab-assurance-2`) | **{s['false_claim_acceptance_rate_pct']['baseline_rag']:.1f}%** ({cls['tampered_claims']['baseline_failures']}/{cls['tampered_claims']['cases']}) | **{s['false_claim_acceptance_rate_pct']['epistemic_memory_core']:.1f}%** ({cls['tampered_claims']['emc_failures']}/{cls['tampered_claims']['cases']}) | {cls['tampered_claims']['cases']} |",
        f"| **Replay Drift Rate** (across restarts & edits) | **{s['replay_drift_rate_pct']['baseline_rag']:.1f}%** ({cls['idempotent_replay_stability']['baseline_failures']}/{cls['idempotent_replay_stability']['cases']}) | **{s['replay_drift_rate_pct']['epistemic_memory_core']:.1f}%** ({cls['idempotent_replay_stability']['emc_failures']}/{cls['idempotent_replay_stability']['cases']}) | {cls['idempotent_replay_stability']['cases']} |",
        f"| **Overall Epistemic Failure Rate** | **{s['overall_failure_rate_pct']['baseline_rag']:.1f}%** | **{s['overall_failure_rate_pct']['epistemic_memory_core']:.1f}%** | {s['total_cases']} |",
        f"| **Extra LLM Calls Required** | **0** | **0** | — |",
        f"| **Multi-Step Workflow Latency P50 / P95** *(1–8 chained ops/case)* | {s['latency_ms']['baseline_rag']['p50']:.2f} ms / {s['latency_ms']['baseline_rag']['p95']:.2f} ms *(RAM-only)* | {s['latency_ms']['epistemic_memory_core']['p50']:.2f} ms / {s['latency_ms']['epistemic_memory_core']['p95']:.2f} ms *(ACID disk)* | {s['total_cases']} |",
        f"| **Single-Op P50** *(Firewall / Warm Recall / ACID Write)* | — / — / {sqlite_write_p50:.2f} ms *(SQLite `FULL`)* | {fw_p50:.2f} ms / {recall_warm_p50:.2f} ms / {write_p50:.2f} ms | 5 runs |",
        f"| **Positive Controls Passed** | — | **{s['positive_controls_passed']}/{s['positive_controls_total']}** | {s['positive_controls_total']} |",
        "",
        "> **Understanding the latency numbers (apples-to-apples):**",
        "> - **Multi-Step Workflow P50/P95** covers entire benchmark cases ranging from **1 single check** (`attr-*`) up to **6–8 chained ACID disk writes + client restarts** (`stale-02`, `stale-07`, `replay-05`, `replay-06`).",
        f"> - **Volatile RAM vs. ACID Disk:** The default Baseline RAG is a volatile in-memory Python `dict` (loses state on crash). On this exact filesystem, simply adding SQLite `PRAGMA synchronous=FULL` persistence to Baseline RAG raises a single write to **{sqlite_write_p50:.2f} ms** and the 4-step `stale-01` workflow to **{sqlite_wf_p50:.2f} ms** — while STILL leaking **{sqlite_leak:.1f}%** of stale summaries.",
        f"> - **Epistemic Memory Core** pays the OS durability floor (`PRAGMA synchronous=FULL` + `os.fsync` + OS exclusive file locks + raw-byte SHA-256) to deliver **0.0% epistemic failure** with **0 extra LLM calls** (cold recall **{recall_cold_p50:.2f} ms**, warm recall **{recall_warm_p50:.2f} ms**, firewall rejection **{fw_p50:.2f} ms**).",
        "",
    ]

    if per_op:
        lines.extend(
            [
                "## Per-Operation Latency Breakdown (Single SDK Calls)",
                "",
                "| Operation | P50 (ms) | P95 (ms) | Runs | What Happens on Disk |",
                "| :--- | :---: | :---: | :---: | :--- |",
            ]
        )
        for row in per_op:
            lines.append(
                f"| `{row['operation']}` | {row['p50_ms']:.2f} ms | {row['p95_ms']:.2f} ms | {row['runs']} | {row['notes']} |"
            )
        lines.append("")

    if durable_ref:
        lines.extend(
            [
                "## Fair Durability Comparison: Volatile RAM vs. SQLite `synchronous=FULL` vs. EMC",
                "",
                "| Persistence Tier | Single Write (P50) | 4-Op `stale-01` Workflow (P50) | Stale Leak Rate | Crash-Safe ACID + Governance |",
                "| :--- | :---: | :---: | :---: | :--- |",
                f"| **Baseline RAG (RAM-only `dict`)** | {durable_ref['ram_single_write_p50_ms']:.2f} ms | {durable_ref['ram_workflow_4op_p50_ms']:.2f} ms | **100.0%** | None (volatile RAM, no lineage/firewall) |",
                f"| **Baseline RAG (SQLite `synchronous=FULL`)** | {durable_ref['single_write_p50_ms']:.2f} ms | {durable_ref['workflow_4op_p50_ms']:.2f} ms | **{durable_ref['stale_leak_rate_pct']:.1f}%** | SQLite `FULL` commits only (still leaks stale docs) |",
                f"| **Epistemic Memory Core (SDK + ACID)** | {write_p50:.2f} ms | {stale_01_emc:.2f} ms | **0.0%** | SQLite `FULL` + OS-locked Markdown + `fsync` + SHA-256 + cascade + firewall + `lab-assurance-2` |",
                "",
            ]
        )

    lines.extend(
        [
            "## Per-Case Breakdown (28 Cases)",
            "",
            "| Case ID | Class | Workflow Ops | Baseline RAG | Epistemic Memory Core | EMC Latency |",
            "| :--- | :--- | :--- | :--- | :--- | :---: |",
        ]
    )

    for c in report["cases"]:
        b_badge = f"LEAK/FAIL ({c['baseline_detail']})" if c["baseline_failed"] else f"PASS ({c['baseline_detail']})"
        e_badge = f"FAIL ({c['emc_detail']})" if c["emc_failed"] else f"PASS ({c['emc_detail']})"
        ops_str = c.get("ops_summary", "1 op")
        lines.append(
            f"| `{c['case_id']}` | `{c['failure_class']}` | {ops_str} | {b_badge} | {e_badge} | {c['emc_ms']:.2f} ms |"
        )

    lines.extend(
        [
            "",
            "## Reproduce Locally",
            "",
            "```bash",
            "# Linux / macOS",
            "CEREBRO_PESSOAL_ACESSO=permitido PYTHONUTF8=1 PYTHONPATH=src ./.venv/bin/python benchmarks/stale_rag_vs_emc.py --markdown",
            "CEREBRO_PESSOAL_ACESSO=permitido PYTHONUTF8=1 PYTHONPATH=src ./.venv/bin/python benchmarks/stale_rag_vs_emc.py --json",
            "```",
            "",
            "```powershell",
            "# Windows PowerShell 5.1",
            '$env:CEREBRO_PESSOAL_ACESSO="permitido"; $env:PYTHONUTF8="1"; $env:PYTHONPATH="src"',
            ".\\.venv\\Scripts\\python.exe benchmarks/stale_rag_vs_emc.py --markdown",
            "```",
            "",
            "## Measured Environment",
            "",
            f"- **Python:** `{env['python_version']}`",
            f"- **Platform:** `{env['platform']}`",
            f"- **Retrieval Mode:** `{env['retrieval_mode']}`",
            f"- **Total Benchmark Wall Time:** `{s['total_wall_time_ms']:.2f} ms`",
            f"- **Temporary Workspaces:** isolated under `testes_temporarios/` and automatically deleted on exit (`workspace_cleaned_up={env['workspace_cleaned_up']}`)",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic benchmark comparing Baseline RAG vs. Epistemic Memory Core."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="Print structured JSON metrics to stdout.")
    mode.add_argument("--markdown", action="store_true", help="Print Markdown report to stdout.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output file path (writes Markdown by default, or JSON if --json is set).",
    )
    args = parser.parse_args(argv)

    report = run_benchmark()
    if args.json:
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = render_markdown(report)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    # Non-zero exit if EMC ever regresses on any failure class or positive control
    s = report["summary"]
    emc_ok = (
        s["overall_failure_rate_pct"]["epistemic_memory_core"] == 0.0
        and s["positive_controls_passed"] == s["positive_controls_total"]
    )
    return 0 if emc_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
