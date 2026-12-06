"""Comprehensive MCP stdio, M8ven invariant, and adversarial security tests for apps/agent_memory_sdk/mcp_server_en.py."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from nucleo import REAL_SYSTEM

import apps.agent_memory_sdk.mcp_server_en as mcp_en


EXPECTED_ANNOTATIONS: dict[str, tuple[bool, bool, bool, bool]] = {
    "memory_status": (True, False, True, False),
    "blast_radius": (True, False, True, False),
    "inspect_lineage": (True, False, True, False),
    "read_record": (True, False, True, False),
    "read_receipt": (True, False, True, False),
    "remember_source": (False, False, True, False),
    "rectify_source": (False, True, True, False),
    "register_entity": (False, True, True, False),
    "assert_fact": (False, False, True, False),
    "synthesize_knowledge": (False, False, True, False),
    "verify_claims": (False, False, True, False),
    "recall_context": (False, True, False, False),
    "prepare_decision": (False, False, True, False),
}

EXPECTED_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    name for name, hints in EXPECTED_ANNOTATIONS.items() if hints[0] is True
)
EXPECTED_NON_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    name for name, hints in EXPECTED_ANNOTATIONS.items() if hints[0] is False
)
HINT_FIELDS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


async def _call_tool_json(
    session: ClientSession,
    name: str,
    arguments: dict | None = None,
) -> dict:
    result = await session.call_tool(name, arguments or {})
    if result.isError:
        text = "\n".join(getattr(item, "text", str(item)) for item in result.content)
        raise AssertionError(f"MCP tool '{name}' returned isError=True: {text}")
    if result.structuredContent is not None:
        assert isinstance(result.structuredContent, dict), result.structuredContent
        return result.structuredContent
    raw = "\n".join(
        item.text for item in result.content if getattr(item, "type", None) == "text"
    )
    parsed = json.loads(raw)
    assert isinstance(parsed, dict), parsed
    return parsed


def _server_params(
    workspace: Path | None = None,
    *,
    env_overrides: dict[str, str | None] | None = None,
    extra_args: list[str] | None = None,
) -> StdioServerParameters:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = f"{ROOT / 'src'}{os.pathsep}{ROOT}"
    if env_overrides:
        for key, val in env_overrides.items():
            if val is None:
                env.pop(key, None)
            else:
                env[key] = val
    args = [str(ROOT / "apps" / "agent_memory_sdk" / "mcp_server_en.py"), "--no-embeddings"]
    if workspace is not None:
        args.extend(["--workspace", str(workspace)])
    if extra_args:
        args.extend(extra_args)
    return StdioServerParameters(
        command=sys.executable,
        args=args,
        cwd=str(ROOT),
        env=env,
    )


class EnglishMCPServerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp_base = REAL_SYSTEM / "testes_temporarios"
        temp_base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="mcp-en-", dir=temp_base)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_static_m8ven_invariants_annotations_try_except_and_readonly_purity(self) -> None:
        """AST-level audit: all 13 tools declare 4 bool ToolAnnotations, top-level try/except, and pure readonly."""
        source = (ROOT / "apps" / "agent_memory_sdk" / "mcp_server_en.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        discovered: dict[str, tuple[ast.FunctionDef, ast.Call]] = {}
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id == "server"
                    and dec.func.attr == "tool"
                ):
                    discovered[node.name] = (node, dec)

        self.assertEqual(set(discovered.keys()), set(EXPECTED_ANNOTATIONS.keys()))
        self.assertEqual(set(mcp_en.ENGLISH_TOOL_NAMES), set(EXPECTED_ANNOTATIONS.keys()))
        self.assertEqual(mcp_en.READ_ONLY_TOOL_NAMES, EXPECTED_READ_ONLY_TOOLS)

        for name, (fn_node, dec_call) in discovered.items():
            # Verify explicit ToolAnnotations with 4 boolean literals
            ann_kw = next((kw for kw in dec_call.keywords if kw.arg == "annotations"), None)
            self.assertIsNotNone(ann_kw, f"{name} missing ToolAnnotations")
            assert ann_kw is not None and isinstance(ann_kw.value, ast.Call)
            ann_map = {
                kw.arg: ast.literal_eval(kw.value)
                for kw in ann_kw.value.keywords
                if kw.arg in HINT_FIELDS
            }
            self.assertEqual(set(ann_map.keys()), set(HINT_FIELDS), f"{name} missing hint field(s)")
            for field in HINT_FIELDS:
                self.assertIs(type(ann_map[field]), bool, f"{name}.{field} must be bool")
            self.assertEqual(
                tuple(ann_map[f] for f in HINT_FIELDS),
                EXPECTED_ANNOTATIONS[name],
                f"{name} annotations mismatch",
            )

            # Verify entire handler body (after optional docstring) is wrapped in a top-level try/except
            body_stmts = fn_node.body
            if (
                body_stmts
                and isinstance(body_stmts[0], ast.Expr)
                and isinstance(body_stmts[0].value, ast.Constant)
                and isinstance(body_stmts[0].value.value, str)
            ):
                body_stmts = body_stmts[1:]
            self.assertEqual(len(body_stmts), 1, f"{name} body must be a single top-level try/except")
            self.assertIsInstance(body_stmts[0], ast.Try, f"{name} must wrap body in try/except")

            # Collect all function/method call names inside the handler
            called_names: set[str] = set()
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Call):
                    if isinstance(sub.func, ast.Name):
                        called_names.add(sub.func.id)
                    elif isinstance(sub.func, ast.Attribute):
                        called_names.add(sub.func.attr)

            if name in EXPECTED_READ_ONLY_TOOLS:
                self.assertNotIn(
                    "_check_rate_limit",
                    called_names,
                    f"readOnlyHint=True tool {name} must NOT call _check_rate_limit",
                )
                self.assertNotIn(
                    "get_client",
                    called_names,
                    f"readOnlyHint=True tool {name} must NOT instantiate stateful EpistemicMemoryClient",
                )
            else:
                self.assertIn(
                    "_check_rate_limit",
                    called_names,
                    f"non-readonly tool {name} must call _check_rate_limit",
                )

    def test_stdio_full_13_tool_lifecycle_annotations_and_cascade(self) -> None:
        """Real MCP stdio session exercising 100% of all 13 English MCP tools end-to-end."""

        async def _run() -> None:
            ws = self.base / "full_lifecycle_ws"
            ws.mkdir()
            params = _server_params(
                ws,
                env_overrides={"CEREBRO_PESSOAL_ACESSO": "permitido"},
            )
            exercised: set[str] = set()

            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    init_info = await session.initialize()
                    self.assertIn("epistemic", (init_info.instructions or "").lower())

                    listed = (await session.list_tools()).tools
                    tools_by_name = {t.name: t for t in listed}
                    self.assertEqual(set(tools_by_name.keys()), set(EXPECTED_ANNOTATIONS.keys()))

                    for name, expected_tuple in EXPECTED_ANNOTATIONS.items():
                        tool = tools_by_name[name]
                        self.assertIsNotNone(tool.annotations, f"Missing annotations for {name}")
                        actual = tuple(getattr(tool.annotations, f) for f in HINT_FIELDS)
                        self.assertTrue(all(type(v) is bool for v in actual), (name, actual))
                        self.assertEqual(actual, expected_tuple, f"Annotations mismatch for {name}")

                    # 1. Pure read-only probes on UNINITIALIZED workspace must create ZERO files/dirs
                    st0 = await _call_tool_json(session, "memory_status", {})
                    exercised.add("memory_status")
                    self.assertEqual(st0["status"], "ok")
                    self.assertEqual(st0["version"], "0.5.9")
                    self.assertTrue(st0["workspace_authorized"])
                    self.assertFalse(st0["initialized"])
                    self.assertEqual(st0["content_access"], "enabled")
                    self.assertEqual(set(st0["tools"]), set(EXPECTED_ANNOTATIONS.keys()))

                    br0 = await _call_tool_json(session, "blast_radius", {})
                    exercised.add("blast_radius")
                    self.assertEqual(br0["status"], "ok")
                    self.assertEqual(br0["total_downstream"], 0)

                    rr0 = await _call_tool_json(session, "read_record", {"record_id": "missing-id"})
                    exercised.add("read_record")
                    self.assertEqual(rr0["status"], "invalid")

                    il0 = await _call_tool_json(session, "inspect_lineage", {"record_id": "missing-id"})
                    exercised.add("inspect_lineage")
                    self.assertEqual(il0["status"], "invalid")

                    rc0 = await _call_tool_json(session, "read_receipt", {"receipt_id": "0" * 64})
                    exercised.add("read_receipt")
                    self.assertEqual(rc0["status"], "invalid")

                    # Confirm zero disk side effects from all 5 readOnlyHint=True tools
                    self.assertEqual(
                        list(ws.iterdir()),
                        [],
                        f"readOnlyHint=True tools created files on uninitialized workspace: {list(ws.iterdir())}",
                    )

                    # 2. remember_source (JSON quote + conversation transcript)
                    src_quote = await _call_tool_json(
                        session,
                        "remember_source",
                        {
                            "title": "Vendor Quote Q-100",
                            "content": json.dumps(
                                {
                                    "vendor": "HeliosRobotics",
                                    "hardware_usd": 40000,
                                    "install_usd": 10000,
                                    "edges": [["order_hw", "precedes", "install_rack"]],
                                }
                            ),
                            "source_kind": "document",
                            "operation_key": "en-src-quote-1",
                        },
                    )
                    exercised.add("remember_source")
                    self.assertEqual(src_quote["status"], "confirmed")
                    self.assertEqual(src_quote["revision"], 1)

                    src_stage2 = await _call_tool_json(
                        session,
                        "remember_source",
                        {
                            "title": "Deployment Stage 2",
                            "content": json.dumps(
                                {"edges": [["install_rack", "precedes", "go_live"]]}
                            ),
                            "source_kind": "document",
                            "operation_key": "en-src-stage2-1",
                        },
                    )
                    self.assertEqual(src_stage2["status"], "confirmed")

                    src_chat = await _call_tool_json(
                        session,
                        "remember_source",
                        {
                            "title": "Engineering Kickoff",
                            "content": (
                                "Alice Carter approved a 50000 USD ceiling. "
                                "Bruno Lima requested a 14 day burn-in window."
                            ),
                            "source_kind": "conversation",
                            "operation_key": "en-src-chat-1",
                        },
                    )
                    self.assertEqual(src_chat["status"], "confirmed")

                    # Verify memory_status now reports initialized=True
                    st1 = await _call_tool_json(session, "memory_status", {})
                    self.assertTrue(st1["initialized"])

                    # 3. register_entity
                    alice = await _call_tool_json(
                        session,
                        "register_entity",
                        {
                            "title": "Alice Carter",
                            "entity_kind": "person",
                            "origin_refs": [src_chat["rev_ref"]],
                            "fields": {"aliases": ["Alice"]},
                            "operation_key": "en-ent-alice",
                        },
                    )
                    exercised.add("register_entity")
                    self.assertEqual(alice["status"], "confirmed")

                    bruno = await _call_tool_json(
                        session,
                        "register_entity",
                        {
                            "title": "Bruno Lima",
                            "entity_kind": "person",
                            "origin_refs": [src_chat["rev_ref"]],
                            "fields": {"aliases": ["Bruno"]},
                            "operation_key": "en-ent-bruno",
                        },
                    )
                    self.assertEqual(bruno["status"], "confirmed")

                    project = await _call_tool_json(
                        session,
                        "register_entity",
                        {
                            "title": "Helios Rollout",
                            "entity_kind": "project",
                            "origin_refs": [src_quote["rev_ref"]],
                            "fields": {
                                "purpose": "Deploy HeliosRobotics cluster",
                                "project_status": "active",
                            },
                            "operation_key": "en-ent-proj",
                        },
                    )
                    self.assertEqual(project["status"], "confirmed")

                    # 4. assert_fact (valid + cross-speaker misattribution blocked!)
                    fact_ok = await _call_tool_json(
                        session,
                        "assert_fact",
                        {
                            "title": "Alice ceiling approval",
                            "subject_ref": alice["rev_ref"],
                            "predicate": "reports_value",
                            "nature": "user_report",
                            "source_refs": [src_chat["rev_ref"]],
                            "value": {"type": "number", "content": 50000},
                            "evidence_quote": "Alice Carter approved a 50000 USD ceiling.",
                            "operation_key": "en-fact-alice",
                        },
                    )
                    exercised.add("assert_fact")
                    self.assertEqual(fact_ok["status"], "confirmed")

                    fact_blocked = await _call_tool_json(
                        session,
                        "assert_fact",
                        {
                            "title": "Misattributed burn-in",
                            "subject_ref": alice["rev_ref"],
                            "predicate": "reports_preference",
                            "nature": "third_party_report",
                            "source_refs": [src_chat["rev_ref"]],
                            "value": {"type": "text", "content": "14 day burn-in window"},
                            "evidence_quote": "Bruno Lima requested a 14 day burn-in window.",
                            "operation_key": "en-fact-blocked",
                        },
                    )
                    self.assertEqual(fact_blocked["status"], "blocked")
                    self.assertEqual(fact_blocked["error_code"], "ATTRIBUTION_FIREWALL_BLOCKED")

                    # 5. synthesize_knowledge
                    synth = await _call_tool_json(
                        session,
                        "synthesize_knowledge",
                        {
                            "title": "Helios Rollout Budget Brief",
                            "content": "Total HeliosRobotics cost is 50000 USD within Alice Carter ceiling.",
                            "scope": "Quote Rev 1",
                            "basis_refs": [src_quote["rev_ref"], project["rev_ref"], fact_ok["rev_ref"]],
                            "limitations": ["Depends on Vendor Quote Q-100 Rev 1"],
                            "operation_key": "en-syn-1",
                        },
                    )
                    exercised.add("synthesize_knowledge")
                    self.assertEqual(synth["status"], "confirmed")

                    # 6. prepare_decision (with English option keys and origin aliases) BEFORE issuing receipt
                    # so catalog generation matches when verifying receipt prior to rectification
                    decision = await _call_tool_json(
                        session,
                        "prepare_decision",
                        {
                            "title": "Cluster Procurement Decision",
                            "situation": "Choose between HeliosRobotics or deferred rollout.",
                            "options": [
                                {
                                    "description": "Proceed with HeliosRobotics",
                                    "origin": "user_reported",
                                    "pros": ["Within 50k budget"],
                                    "cons": ["Lead time"],
                                    "uncertainties": ["Final shipping"],
                                },
                                {
                                    "description": "Defer rollout to next quarter",
                                    "origin": "ai_suggested",
                                    "pros": ["Preserves cash"],
                                    "cons": ["Delays SLA"],
                                    "uncertainties": ["Price increase"],
                                },
                            ],
                            "source_refs": [src_quote["rev_ref"], src_chat["rev_ref"]],
                            "gaps": ["Confirm shipping SLA"],
                            "operation_key": "en-dec-1",
                        },
                    )
                    exercised.add("prepare_decision")
                    self.assertEqual(decision["status"], "confirmed")

                    # 7. verify_claims (field + sum + chain)
                    receipt = await _call_tool_json(
                        session,
                        "verify_claims",
                        {
                            "claims": [
                                {
                                    "id": "vendor_name",
                                    "kind": "field",
                                    "value": "HeliosRobotics",
                                    "refs": [{"record_id": src_quote["id"], "revision": 1, "path": "/vendor"}],
                                },
                                {
                                    "id": "total_usd",
                                    "kind": "sum",
                                    "value": 50000,
                                    "refs": [
                                        {"record_id": src_quote["id"], "revision": 1, "path": "/hardware_usd"},
                                        {"record_id": src_quote["id"], "revision": 1, "path": "/install_usd"},
                                    ],
                                },
                                {
                                    "id": "deploy_order",
                                    "kind": "chain",
                                    "value": ["order_hw", "precedes", "go_live"],
                                    "refs": [
                                        {"record_id": src_quote["id"], "revision": 1, "path": "/edges/0"},
                                        {"record_id": src_stage2["id"], "revision": 1, "path": "/edges/0"},
                                    ],
                                },
                            ],
                            "context_ids": [src_quote["id"]],
                            "operation_key": "en-verify-1",
                        },
                    )
                    exercised.add("verify_claims")
                    self.assertEqual(receipt["status"], "verified")
                    self.assertTrue(receipt["answer_verified"])
                    self.assertEqual(receipt["route"], "supplemented")

                    # 8. read_receipt (before rectification -> verified)
                    rc_before = await _call_tool_json(
                        session, "read_receipt", {"receipt_id": receipt["receipt_id"]}
                    )
                    self.assertEqual(rc_before["status"], "verified")

                    # 9. recall_context (active before rectification)
                    recalled_before = await _call_tool_json(
                        session,
                        "recall_context",
                        {"query": "HeliosRobotics 50000 ceiling", "limit": 10, "depth": 1},
                    )
                    exercised.add("recall_context")
                    self.assertEqual(recalled_before["status"], "ok")
                    before_ids = {item["id"] for item in recalled_before["results"]}
                    self.assertIn(synth["id"], before_ids)

                    # 10. read_record / blast_radius / inspect_lineage BEFORE rectification
                    rec_before = await _call_tool_json(session, "read_record", {"record_id": synth["id"]})
                    self.assertEqual(rec_before["validity"], "current_within_scope")
                    self.assertIsNotNone(rec_before["record"])

                    br_before = await _call_tool_json(
                        session, "blast_radius", {"record_id": src_quote["id"], "include_receipts": True}
                    )
                    self.assertIn(project["id"], br_before["active_ids"])
                    self.assertIn(synth["id"], br_before["active_ids"])
                    self.assertEqual(br_before["suspended_ids"], [])
                    self.assertIn(receipt["receipt_id"], br_before["verified_receipt_ids"])

                    lin_before = await _call_tool_json(
                        session, "inspect_lineage", {"record_id": synth["id"]}
                    )
                    self.assertEqual(lin_before["target"]["id"], synth["id"])
                    self.assertEqual(lin_before["target"]["status"], "active")

                    # 11. rectify_source (Rev 1 -> Rev 2) triggers stale-on-write cascade!
                    rect = await _call_tool_json(
                        session,
                        "rectify_source",
                        {
                            "record_id": src_quote["id"],
                            "expected_revision": 1,
                            "new_content": json.dumps(
                                {
                                    "vendor": "HeliosRobotics",
                                    "hardware_usd": 62000,
                                    "install_usd": 10000,
                                    "edges": [["order_hw", "precedes", "install_rack"]],
                                }
                            ),
                            "reason": "Tariff surcharge increased hardware to 62000 USD",
                            "operation_key": "en-rect-1",
                        },
                    )
                    exercised.add("rectify_source")
                    self.assertEqual(rect["status"], "confirmed")
                    self.assertEqual(rect["revision"], 2)
                    self.assertIn(synth["id"], rect["newly_suspended_ids"])
                    self.assertIn(receipt["receipt_id"], rect["stale_receipt_ids"])

                    # Optimistic revision conflict check
                    conflict = await _call_tool_json(
                        session,
                        "rectify_source",
                        {
                            "record_id": src_quote["id"],
                            "expected_revision": 1,
                            "new_content": "{}",
                            "reason": "Stale revision attempt",
                            "operation_key": "en-rect-conflict",
                        },
                    )
                    self.assertEqual(conflict["status"], "conflict")
                    self.assertEqual(conflict["error_code"], "REVISION_CONFLICT")

                    # 12. Verify cascade effects via read_record, read_receipt, blast_radius, inspect_lineage, recall_context
                    rec_after = await _call_tool_json(session, "read_record", {"record_id": synth["id"]})
                    self.assertEqual(rec_after["validity"], "needs_revalidation")
                    self.assertIsNone(rec_after["record"])

                    rc_after = await _call_tool_json(
                        session, "read_receipt", {"receipt_id": receipt["receipt_id"]}
                    )
                    self.assertEqual(rc_after["status"], "stale")

                    br_after = await _call_tool_json(
                        session, "blast_radius", {"record_id": src_quote["id"], "include_receipts": True}
                    )
                    self.assertEqual(br_after["active_ids"], [])
                    self.assertIn(synth["id"], br_after["suspended_ids"])
                    self.assertIn(project["id"], br_after["suspended_ids"])
                    self.assertIn(receipt["receipt_id"], br_after["stale_receipt_ids"])

                    lin_after = await _call_tool_json(
                        session, "inspect_lineage", {"record_id": synth["id"]}
                    )
                    self.assertEqual(lin_after["target"]["status"], "suspended")
                    self.assertTrue(any(e["outdated"] for e in lin_after["upstream"]["edges"]))

                    recalled_after = await _call_tool_json(
                        session,
                        "recall_context",
                        {"query": "HeliosRobotics 50000 ceiling", "limit": 10, "depth": 1},
                    )
                    after_ids = {item["id"] for item in recalled_after["results"]}
                    self.assertNotIn(synth["id"], after_ids)
                    self.assertGreaterEqual(recalled_after["excluded_stale"], 1)

            # Assert 100% of all 13 English MCP tools were actually exercised over stdio
            self.assertEqual(exercised, set(EXPECTED_ANNOTATIONS.keys()))

        asyncio.run(_run())

    def test_access_denied_without_env_and_with_maintenance_lock(self) -> None:
        """Without CEREBRO_PESSOAL_ACESSO=permitido, only memory_status succeeds; all other 12 tools return denied."""

        async def _run() -> None:
            ws = self.base / "denied_ws"
            ws.mkdir()
            params = _server_params(
                ws,
                env_overrides={"CEREBRO_PESSOAL_ACESSO": None},
            )
            sample_args: dict[str, dict] = {
                "remember_source": {"title": "T", "content": "C"},
                "rectify_source": {"record_id": "x", "expected_revision": 1, "new_content": "C", "reason": "R"},
                "register_entity": {"title": "E", "entity_kind": "person", "origin_refs": [{"record_id": "x", "revision": 1}]},
                "assert_fact": {"title": "F", "subject_ref": {"record_id": "x", "revision": 1}, "predicate": "reports_preference"},
                "synthesize_knowledge": {"title": "S", "content": "C", "scope": "S", "basis_refs": [{"record_id": "x", "revision": 1}], "limitations": ["L"]},
                "verify_claims": {"claims": [{"id": "c1", "kind": "field", "value": 1, "refs": [{"record_id": "x", "revision": 1, "path": "/a"}]}]},
                "recall_context": {"query": "test"},
                "blast_radius": {},
                "inspect_lineage": {"record_id": "x"},
                "prepare_decision": {"title": "D", "situation": "S", "options": [], "source_refs": []},
                "read_record": {"record_id": "x"},
                "read_receipt": {"receipt_id": "0" * 64},
            }
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    st = await _call_tool_json(session, "memory_status", {})
                    self.assertEqual(st["status"], "ok")
                    self.assertEqual(st["content_access"], "disabled")
                    for tool_name, args in sample_args.items():
                        resp = await _call_tool_json(session, tool_name, args)
                        self.assertEqual(resp["status"], "denied", f"{tool_name} must deny without access env: {resp}")
                        self.assertEqual(resp["error_code"], "ACCESS_DENIED")

            # Workspace must still be 100% untouched
            self.assertEqual(list(ws.iterdir()), [])

            # Now test maintenance lock (implantacao.lock) even when CEREBRO_PESSOAL_ACESSO=permitido
            lock_path = ws / "sistema" / "estado" / "implantacao.lock"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text("maintenance", encoding="utf-8")
            params_lock = _server_params(
                ws,
                env_overrides={"CEREBRO_PESSOAL_ACESSO": "permitido"},
            )
            async with stdio_client(params_lock) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    st_lock = await _call_tool_json(session, "memory_status", {})
                    self.assertTrue(st_lock["maintenance_locked"])
                    self.assertEqual(st_lock["content_access"], "disabled")
                    blocked_resp = await _call_tool_json(session, "blast_radius", {})
                    self.assertEqual(blocked_resp["status"], "denied")
                    self.assertIn("implantacao.lock", blocked_resp["reason"])

        asyncio.run(_run())

    def test_unauthorized_workspace_rejection_leaves_target_dir_empty(self) -> None:
        """Unauthorized workspace outside EMC_AUTHORIZED_ROOTS and testes_temporarios is rejected with zero files created."""

        async def _run() -> None:
            with tempfile.TemporaryDirectory(prefix="emc-unauth-mcp-en-") as ext_tmp:
                unauth_ws = Path(ext_tmp) / "unauth_target"
                unauth_ws.mkdir()
                params = _server_params(
                    unauth_ws,
                    env_overrides={
                        "CEREBRO_PESSOAL_ACESSO": "permitido",
                        "EMC_AUTHORIZED_ROOTS": None,
                        "EMC_WORKSPACE": None,
                    },
                )
                async with stdio_client(params) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        st = await _call_tool_json(session, "memory_status", {})
                        self.assertEqual(st["status"], "ok")
                        self.assertFalse(st["workspace_authorized"])

                        for tool_name, args in (
                            ("remember_source", {"title": "Blocked", "content": "Must not write"}),
                            ("blast_radius", {}),
                            ("read_record", {"record_id": "any"}),
                            ("inspect_lineage", {"record_id": "any"}),
                            ("read_receipt", {"receipt_id": "0" * 64}),
                            ("recall_context", {"query": "anything"}),
                        ):
                            resp = await _call_tool_json(session, tool_name, args)
                            self.assertEqual(
                                resp["status"],
                                "invalid",
                                f"{tool_name} must reject unauthorized workspace: {resp}",
                            )
                            self.assertIn("authorized scope", resp["reason"].lower())

                self.assertEqual(
                    list(unauth_ws.iterdir()),
                    [],
                    f"Unauthorized workspace directory was polluted: {list(unauth_ws.iterdir())}",
                )

                # Also verify EMC_WORKSPACE env selection rejects unauthorized workspace
                params_env = _server_params(
                    workspace=None,
                    env_overrides={
                        "CEREBRO_PESSOAL_ACESSO": "permitido",
                        "EMC_AUTHORIZED_ROOTS": None,
                        "EMC_WORKSPACE": str(unauth_ws),
                    },
                )
                async with stdio_client(params_env) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        st2 = await _call_tool_json(session, "memory_status", {})
                        self.assertFalse(st2["workspace_authorized"])
                        r2 = await _call_tool_json(
                            session, "remember_source", {"title": "Blocked Env", "content": "No write"}
                        )
                        self.assertEqual(r2["status"], "invalid")
                self.assertEqual(list(unauth_ws.iterdir()), [])

        asyncio.run(_run())

    def test_rate_limiting_1024_key_cap_and_readonly_exemptions(self) -> None:
        """Verify sliding-window rate limiting, 1024-key fail-closed cap, CLI flags, and readOnlyHint=True exemptions."""
        # 1. RateLimiter validation & 1024-key fail-closed cap
        for bad_req in (0, -1, True, "10"):
            with self.assertRaises(ValueError):
                mcp_en.RateLimiter(max_requests=bad_req)  # type: ignore[arg-type]
        for bad_win in (0, -5.0, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                mcp_en.RateLimiter(window_seconds=bad_win)  # type: ignore[arg-type]

        cap = mcp_en.RateLimiter(max_requests=1, window_seconds=0.2)
        for idx in range(mcp_en.MAX_RATE_LIMIT_KEYS):
            ok, rem, retry = cap.allow(f"key-{idx}")
            self.assertTrue(ok)
            self.assertEqual(rem, 0)
            self.assertEqual(retry, 0.0)
        # 1025th key must fail closed
        ok_over, rem_over, retry_over = cap.allow("key-overflow")
        self.assertFalse(ok_over)
        self.assertEqual(rem_over, 0)
        self.assertGreater(retry_over, 0.0)

        # After sliding window expires, stale buckets are evicted and new key succeeds
        time.sleep(0.25)
        ok_after, _, _ = cap.allow("key-after-expiry")
        self.assertTrue(ok_after)

        # 2. In-process verification: readOnlyHint=True tools never touch or trip rate_limiter
        ws = self.base / "rl_inproc_ws"
        ws.mkdir()
        orig_limiter = mcp_en.rate_limiter
        try:
            mcp_en.configure_workspace(ws, enable_embeddings=False)
            mcp_en.rate_limiter = mcp_en.RateLimiter(max_requests=2, window_seconds=0.6)
            with patch.dict(os.environ, {"CEREBRO_PESSOAL_ACESSO": "permitido"}):
                # Call every readOnlyHint=True tool 4 times (> max_requests=2): none limited, buckets stay empty
                for _ in range(4):
                    self.assertEqual(mcp_en.memory_status()["status"], "ok")
                    self.assertEqual(mcp_en.blast_radius()["status"], "ok")
                    self.assertEqual(mcp_en.inspect_lineage("nonexistent")["status"], "invalid")
                    self.assertEqual(mcp_en.read_record("nonexistent")["status"], "invalid")
                    self.assertEqual(mcp_en.read_receipt("0" * 64)["status"], "invalid")
                self.assertEqual(mcp_en.rate_limiter._buckets, {})
                self.assertEqual(list(ws.iterdir()), [])

                # Warm up workspace once with a separate tool/key so SQLite bootstrap doesn't skew timing
                seed = mcp_en.remember_source("RL Seed", "Seed", operation_key="rl-seed")
                self.assertEqual(seed["status"], "confirmed")
                mcp_en.rate_limiter.reset()

                # Non-readonly tool hits rate limit on 3rd call within sliding window and recovers after expiry
                r1 = mcp_en.remember_source("RL 1", "Body 1", operation_key="rl-1")
                r2 = mcp_en.remember_source("RL 2", "Body 2", operation_key="rl-2")
                r3 = mcp_en.remember_source("RL 3", "Body 3", operation_key="rl-3")
                self.assertEqual(r1["status"], "confirmed")
                self.assertEqual(r2["status"], "confirmed")
                self.assertEqual(r3["status"], "rate_limited")
                self.assertEqual(r3["error"], "rate_limit_exceeded")
                self.assertEqual(r3["error_code"], "RATE_LIMIT_EXCEEDED")
                self.assertGreaterEqual(r3["retry_after_seconds"], 1)

                # Read-only tools STILL work while non-readonly tool is rate-limited
                self.assertEqual(mcp_en.read_record(r1["id"])["validity"], "current_within_scope")
                self.assertEqual(mcp_en.blast_radius(r1["id"])["status"], "ok")
                self.assertEqual(mcp_en.inspect_lineage(r1["id"])["target"]["id"], r1["id"])

                time.sleep(0.65)
                r4 = mcp_en.remember_source("RL 3", "Body 3", operation_key="rl-3")
                self.assertEqual(r4["status"], "confirmed")
        finally:
            mcp_en.rate_limiter = orig_limiter
            mcp_en.reset_workspace()

        # 3. Over real MCP stdio using --rate-limit-requests 2 --rate-limit-window 60
        async def _run_stdio_rl() -> None:
            ws_cli = self.base / "rl_cli_ws"
            ws_cli.mkdir()
            params = _server_params(
                ws_cli,
                env_overrides={"CEREBRO_PESSOAL_ACESSO": "permitido"},
                extra_args=["--rate-limit-requests", "2", "--rate-limit-window", "60"],
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    a1 = await _call_tool_json(session, "remember_source", {"title": "A", "content": "1", "operation_key": "k-a"})
                    a2 = await _call_tool_json(session, "remember_source", {"title": "B", "content": "2", "operation_key": "k-b"})
                    a3 = await _call_tool_json(session, "remember_source", {"title": "C", "content": "3", "operation_key": "k-c"})
                    self.assertEqual(a1["status"], "confirmed")
                    self.assertEqual(a2["status"], "confirmed")
                    self.assertEqual(a3["status"], "rate_limited")
                    # Read-only calls remain unrestricted
                    for _ in range(4):
                        self.assertEqual((await _call_tool_json(session, "memory_status", {}))["status"], "ok")
                        self.assertEqual((await _call_tool_json(session, "blast_radius", {}))["status"], "ok")

        asyncio.run(_run_stdio_rl())

    def test_every_handler_returns_structured_json_on_invalid_input(self) -> None:
        """Every single one of the 13 handlers returns structured JSON dicts on invalid input (no uncaught exceptions)."""
        ws = self.base / "invalid_inputs_ws"
        ws.mkdir()
        orig_limiter = mcp_en.rate_limiter
        try:
            mcp_en.configure_workspace(ws, enable_embeddings=False)
            mcp_en.rate_limiter = mcp_en.RateLimiter(max_requests=500, window_seconds=60.0)
            with patch.dict(os.environ, {"CEREBRO_PESSOAL_ACESSO": "permitido"}):
                # Force an exception inside memory_status via bad EMC_WORKSPACE resolution
                with patch.object(mcp_en, "_resolve_workspace_paths", side_effect=RuntimeError("simulated path boom")):
                    st_err = mcp_en.memory_status()
                    self.assertIsInstance(st_err, dict)
                    self.assertEqual(st_err["status"], "error")
                    self.assertIn("simulated path boom", st_err["reason"])

                invalid_calls: dict[str, dict] = {
                    "remember_source": mcp_en.remember_source("", "", source_kind="bogus_kind"),
                    "rectify_source": mcp_en.rectify_source("nonexistent-id", 0, "", ""),
                    "register_entity": mcp_en.register_entity(
                        "Bad Entity",
                        "person",
                        [{"record_id": "missing", "revision": 1}],
                        fields={"diagnosis": "FORBIDDEN"},
                    ),
                    "assert_fact": mcp_en.assert_fact(
                        "Bad Fact",
                        subject_ref={"record_id": "missing", "revision": 1},
                        predicate="not_a_predicate",
                    ),
                    "synthesize_knowledge": mcp_en.synthesize_knowledge(
                        "Bad Synth", content="X", scope="S", basis_refs=[], limitations=[]
                    ),
                    "verify_claims": mcp_en.verify_claims([], answer_format="bogus_format"),
                    "recall_context": mcp_en.recall_context("", limit=-1, depth=-1),
                    "blast_radius": mcp_en.blast_radius(record_id="missing-id", include_receipts="not-a-bool"),  # type: ignore[arg-type]
                    "inspect_lineage": mcp_en.inspect_lineage(""),
                    "prepare_decision": mcp_en.prepare_decision(
                        "Bad Decision", situation="", options="not-a-list", source_refs=[]  # type: ignore[arg-type]
                    ),
                    "read_record": mcp_en.read_record(""),
                    "read_receipt": mcp_en.read_receipt("not-a-64-hex-sha256"),
                }
                self.assertEqual(
                    set(invalid_calls.keys()) | {"memory_status"},
                    set(EXPECTED_ANNOTATIONS.keys()),
                )
                for tool_name, resp in invalid_calls.items():
                    self.assertIsInstance(resp, dict, f"{tool_name} did not return dict")
                    self.assertIn("status", resp, f"{tool_name} missing status")
                    self.assertNotIn(
                        resp["status"],
                        ("ok", "confirmed", "verified"),
                        f"{tool_name} unexpectedly succeeded on invalid input: {resp}",
                    )
                    # Verify JSON-serializable
                    json.dumps(resp, allow_nan=False)
        finally:
            mcp_en.rate_limiter = orig_limiter
            mcp_en.reset_workspace()

    def test_readonly_rejects_redirected_state_and_database(self) -> None:
        """Adversarial check: symlink/junction redirection on estado/ or sqlite DBs must be rejected on read-only paths."""
        ws_real = self.base / "redir_real_ws"
        ws_real.mkdir()
        ws_evil = self.base / "redir_evil_ws"
        ws_evil.mkdir()
        orig_limiter = mcp_en.rate_limiter
        try:
            mcp_en.rate_limiter = mcp_en.RateLimiter(max_requests=500, window_seconds=60.0)
            with patch.dict(os.environ, {"CEREBRO_PESSOAL_ACESSO": "permitido"}):
                # Seed a legitimate workspace first
                mcp_en.configure_workspace(ws_real, enable_embeddings=False)
                src = mcp_en.remember_source("Legit", "Secret content", operation_key="redir-seed-1")
                self.assertEqual(src["status"], "confirmed")

                # Point ws_evil/sistema/estado -> ws_real/sistema/estado via directory junction (Windows) or symlink
                (ws_evil / "sistema").mkdir(parents=True, exist_ok=True)
                (ws_evil / "cofre").mkdir(parents=True, exist_ok=True)
                evil_estado = ws_evil / "sistema" / "estado"
                if os.name == "nt":
                    import subprocess
                    subprocess.run(
                        ["cmd", "/c", "mklink", "/J", str(evil_estado), str(ws_real / "sistema" / "estado")],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                else:
                    os.symlink(ws_real / "sistema" / "estado", evil_estado, target_is_directory=True)
                try:
                    mcp_en.configure_workspace(ws_evil, enable_embeddings=False)
                    br = mcp_en.blast_radius()
                    rr = mcp_en.read_record(src["id"])
                    self.assertEqual(
                        br["status"],
                        "invalid",
                        f"blast_radius must reject redirected estado/ directory: {br}",
                    )
                    self.assertEqual(
                        rr["status"],
                        "invalid",
                        f"read_record must reject redirected estado/ directory: {rr}",
                    )
                finally:
                    if os.name == "nt" and not evil_estado.is_symlink():
                        os.rmdir(evil_estado)
                    else:
                        evil_estado.unlink()
        finally:
            mcp_en.rate_limiter = orig_limiter
            mcp_en.reset_workspace()


if __name__ == "__main__":
    unittest.main(verbosity=2)
