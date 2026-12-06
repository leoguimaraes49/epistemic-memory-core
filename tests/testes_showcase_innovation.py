"""Comprehensive QA & adversarial security tests for benchmarks, demo assets, and EpistemicAgentGuard."""
from __future__ import annotations

import http.server
import json
import os
import re
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from nucleo import REAL_SYSTEM
from apps.agent_memory_sdk import (
    EndpointValidationError,
    EpistemicAgentGuard,
    EpistemicAuditReport,
    EpistemicMemoryClient,
    EpistemicVerificationError,
    GuardResult,
    TransportError,
    make_operation_key,
    redact_secrets,
    run_offline_grok_demo,
    validate_endpoint_url,
)


def _decode_gif_frames(data: bytes) -> dict:
    """Independent GIF89a structural & LZW frame parser (no external libs)."""
    if not data.startswith(b"GIF89a"):
        raise AssertionError("Missing GIF89a header")
    if not data.endswith(b"\x3B"):
        raise AssertionError("Missing GIF89a trailer 0x3B")

    width, height, packed, _, _ = struct.unpack("<HHBBB", data[6:13])
    gct_flag = (packed >> 7) & 1
    gct_size = 1 << ((packed & 0x07) + 1)
    pos = 13 + (gct_size * 3 if gct_flag else 0)

    frames: list[bytes] = []
    delays: list[int] = []
    has_netscape_loop = False

    while pos < len(data):
        intro = data[pos]
        pos += 1
        if intro == 0x3B:
            break
        if intro == 0x21:
            label = data[pos]
            pos += 1
            if label == 0xF9:
                blk_len = data[pos]
                _, delay_cs, _ = struct.unpack("<BHB", data[pos + 1 : pos + 1 + blk_len])
                delays.append(delay_cs)
                pos += 1 + blk_len + 1
            else:
                if label == 0xFF and data[pos : pos + 12] == b"\x0BNETSCAPE2.0":
                    has_netscape_loop = True
                while True:
                    sz = data[pos]
                    pos += 1
                    if sz == 0:
                        break
                    pos += sz
        elif intro == 0x2C:
            _, _, fw, fh, fpacked = struct.unpack("<HHHHB", data[pos : pos + 9])
            pos += 9
            if fpacked & 0x80:
                lct_entries = 1 << ((fpacked & 0x07) + 1)
                pos += lct_entries * 3
            min_code = data[pos]
            pos += 1
            lzw = bytearray()
            while True:
                sz = data[pos]
                pos += 1
                if sz == 0:
                    break
                lzw.extend(data[pos : pos + sz])
                pos += sz

            # Decompress LZW stream to validate zero corruption
            clear_code = 1 << min_code
            eoi_code = clear_code + 1
            code_size = min_code + 1
            table: list[bytes] = [bytes([i]) for i in range(clear_code)] + [b"", b""]
            out = bytearray()
            prev: bytes | None = None
            bit_pos = 0
            total_bits = len(lzw) * 8
            while len(out) < fw * fh:
                if bit_pos + code_size > total_bits:
                    break
                code = 0
                for b_i in range(code_size):
                    if (lzw[(bit_pos + b_i) >> 3] >> ((bit_pos + b_i) & 7)) & 1:
                        code |= 1 << b_i
                bit_pos += code_size
                if code == clear_code:
                    code_size = min_code + 1
                    table = [bytes([i]) for i in range(clear_code)] + [b"", b""]
                    prev = None
                    continue
                if code == eoi_code:
                    break
                if code < len(table):
                    entry = table[code]
                elif code == len(table) and prev is not None:
                    entry = prev + prev[:1]
                else:
                    raise AssertionError(f"Corrupted LZW code {code}")
                out.extend(entry)
                if prev is not None and len(table) < 4096:
                    table.append(prev + entry[:1])
                    if len(table) == (1 << code_size) and code_size < 12:
                        code_size += 1
                prev = entry
            if len(out) != fw * fh:
                raise AssertionError(f"Frame pixel count mismatch: {len(out)} != {fw * fh}")
            frames.append(bytes(out))
        else:
            raise AssertionError(f"Unexpected GIF introducer 0x{intro:02x}")

    return {
        "width": width,
        "height": height,
        "frame_count": len(frames),
        "unique_frames": len({hash(f) for f in frames}),
        "delays_cs": delays,
        "looping": has_netscape_loop,
        "size_bytes": len(data),
    }


class _LocalHTTPServer:
    """Thread-backed loopback HTTP server for redirect & 401 secret-redaction tests."""

    def __init__(self, handler_cls: type[http.server.BaseHTTPRequestHandler]) -> None:
        self._handler_cls = handler_cls
        self._httpd: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def __enter__(self) -> "_LocalHTTPServer":
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler_cls)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


class BenchmarkAndDemoAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_base = REAL_SYSTEM / "testes_temporarios"
        self.temp_base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="showcase-test-", dir=self.temp_base)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def _subproc_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["CEREBRO_PESSOAL_ACESSO"] = "permitido"
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = f"{ROOT / 'src'}{os.pathsep}{ROOT}"
        return env

    def test_benchmark_stale_rag_vs_emc_json_markdown_and_cleanup(self) -> None:
        """benchmarks/stale_rag_vs_emc.py runs deterministically, yields 0% EMC failure vs RAG leaks, and cleans temp dir."""
        before_bench_dirs = {p.name for p in self.temp_base.glob("bench-rag-vs-emc-*")}

        # 1. Run --json
        proc_json = subprocess.run(
            [sys.executable, str(ROOT / "benchmarks" / "stale_rag_vs_emc.py"), "--json"],
            cwd=str(ROOT),
            env=self._subproc_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(proc_json.returncode, 0, msg=proc_json.stderr or proc_json.stdout)
        report = json.loads(proc_json.stdout)
        summary = report["summary"]

        self.assertGreaterEqual(summary["total_cases"], 24)
        self.assertEqual(summary["stale_leak_rate_pct"]["epistemic_memory_core"], 0.0)
        self.assertEqual(summary["misattribution_leak_rate_pct"]["epistemic_memory_core"], 0.0)
        self.assertEqual(summary["false_claim_acceptance_rate_pct"]["epistemic_memory_core"], 0.0)
        self.assertEqual(summary["replay_drift_rate_pct"]["epistemic_memory_core"], 0.0)
        self.assertEqual(summary["overall_failure_rate_pct"]["epistemic_memory_core"], 0.0)
        self.assertEqual(summary["extra_llm_calls"]["epistemic_memory_core"], 0)
        self.assertEqual(summary["positive_controls_passed"], summary["positive_controls_total"])
        self.assertGreaterEqual(summary["positive_controls_total"], 4)

        # Baseline RAG must actually demonstrate leaks across all classes
        self.assertGreater(summary["stale_leak_rate_pct"]["baseline_rag"], 0.0)
        self.assertGreater(summary["misattribution_leak_rate_pct"]["baseline_rag"], 0.0)
        self.assertGreater(summary["false_claim_acceptance_rate_pct"]["baseline_rag"], 0.0)
        self.assertGreater(summary["replay_drift_rate_pct"]["baseline_rag"], 0.0)

        # Latency stats present and positive
        self.assertGreater(summary["latency_ms"]["epistemic_memory_core"]["p50"], 0.0)
        self.assertGreaterEqual(
            summary["latency_ms"]["epistemic_memory_core"]["p95"],
            summary["latency_ms"]["epistemic_memory_core"]["p50"],
        )

        # Verify temp workspace cleaned up automatically
        after_bench_dirs = {p.name for p in self.temp_base.glob("bench-rag-vs-emc-*")}
        self.assertEqual(after_bench_dirs, before_bench_dirs)

        # 2. Verify Markdown renderer & --out flag + benchmarks/RESULTS.md presence
        md_out = self.base / "bench_out.md"
        import benchmarks.stale_rag_vs_emc as bench_mod

        rendered_md = bench_mod.render_markdown(report)
        md_out.write_text(rendered_md, encoding="utf-8")
        self.assertIn("| Metric | Baseline RAG | Epistemic Memory Core | Cases |", rendered_md)
        self.assertIn("**0.0%**", rendered_md)
        self.assertIn("stale_rag_vs_emc.py --markdown", rendered_md)

        results_md = ROOT / "benchmarks" / "RESULTS.md"
        self.assertTrue(results_md.is_file(), "benchmarks/RESULTS.md must exist")
        results_text = results_md.read_text(encoding="utf-8")
        self.assertIn("Stale Leak Rate", results_text)
        self.assertIn("Misattribution Leak Rate", results_text)
        self.assertIn("False Claim Acceptance Rate", results_text)
        self.assertIn("0.0%", results_text)

    def test_demo_gif_svg_assets_and_generator_script(self) -> None:
        """docs/demo-stale-cascade.gif & .svg are valid, animated, well-formed, and generator runs cleanly."""
        gif_path = ROOT / "docs" / "demo-stale-cascade.gif"
        svg_path = ROOT / "docs" / "demo-stale-cascade.svg"
        self.assertTrue(gif_path.is_file(), "docs/demo-stale-cascade.gif missing")
        self.assertTrue(svg_path.is_file(), "docs/demo-stale-cascade.svg missing")

        # Validate committed/generated GIF89a asset
        gif_info = _decode_gif_frames(gif_path.read_bytes())
        self.assertEqual((gif_info["width"], gif_info["height"]), (900, 500))
        self.assertEqual(gif_info["frame_count"], 4)
        self.assertEqual(gif_info["unique_frames"], 4, "All 4 GIF frames must be visually distinct")
        self.assertTrue(gif_info["looping"], "GIF89a must contain NETSCAPE2.0 loop extension")
        self.assertLess(gif_info["size_bytes"], 500 * 1024, "GIF must be under 500 KB")
        self.assertTrue(all(d >= 100 for d in gif_info["delays_cs"]))

        # Validate SVG XML well-formedness & zero embedded JavaScript
        svg_text = svg_path.read_text(encoding="utf-8")
        svg_root = ET.fromstring(svg_text.encode("utf-8"))
        self.assertTrue(svg_root.tag.endswith("svg"))
        self.assertEqual(svg_root.attrib.get("viewBox"), "0 0 900 500")
        self.assertNotIn("<script", svg_text.lower())
        self.assertIsNone(re.search(r"\bon[a-z]+\s*=", svg_text, flags=re.IGNORECASE))
        for expected_token in ("show1", "show2", "show3", "show4", "SUSPENDED", "STALE", "excluded_stale"):
            self.assertIn(expected_token, svg_text)

        # Re-run scripts/generate_demo_asset.py into temp output paths and verify cleanup
        before_demo_dirs = {p.name for p in self.temp_base.glob("demo-asset-*")}
        tmp_gif = self.base / "regen.gif"
        tmp_svg = self.base / "regen.svg"
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "generate_demo_asset.py"),
                "--gif-out",
                str(tmp_gif),
                "--svg-out",
                str(tmp_svg),
                "--json",
            ],
            cwd=str(ROOT),
            env=self._subproc_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        summary = json.loads(proc.stdout)
        self.assertEqual(summary["status"], "ok")
        self.assertTrue(summary["gif"]["valid_gif89a"])
        self.assertEqual(summary["gif"]["frames"], 4)

        regen_info = _decode_gif_frames(tmp_gif.read_bytes())
        self.assertEqual(regen_info["frame_count"], 4)
        self.assertEqual(regen_info["unique_frames"], 4)
        ET.fromstring(tmp_svg.read_bytes())

        after_demo_dirs = {p.name for p in self.temp_base.glob("demo-asset-*")}
        self.assertEqual(after_demo_dirs, before_demo_dirs)


class GrokEpistemicGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_base = REAL_SYSTEM / "testes_temporarios"
        self.temp_base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="grok-guard-test-", dir=self.temp_base)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def _subproc_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["CEREBRO_PESSOAL_ACESSO"] = "permitido"
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = f"{ROOT / 'src'}{os.pathsep}{ROOT}"
        return env

    def test_offline_demo_api_and_cli_end_to_end_with_report_exports(self) -> None:
        """Offline demo passes end-to-end via API and CLI, exporting valid HTML/JSON/MD and cleaning up."""
        # 1. Direct API
        ws_api = self.base / "offline_api_ws"
        html_api = self.base / "api_report.html"
        json_api = self.base / "api_report.json"
        md_api = self.base / "api_report.md"

        res = run_offline_grok_demo(
            ws_api,
            enable_embeddings=False,
            html_path=html_api,
            json_path=json_api,
            markdown_path=md_api,
        )
        self.assertIsInstance(res, GuardResult)
        self.assertIsInstance(res.audit_report, EpistemicAuditReport)
        self.assertEqual(res.status, "verified_after_retry")
        self.assertTrue(res.released)
        self.assertEqual(res.retries, 1)
        self.assertGreaterEqual(len(res.blocked_attempts), 1)
        self.assertGreaterEqual(len(res.premise_drifts), 1)
        self.assertIsNotNone(res.receipt_id)
        self.assertRegex(str(res.receipt_id), r"^[a-f0-9]{64}$")
        self.assertRegex(str(res.audit_report.report_sha256), r"^[a-f0-9]{64}$")
        self.assertEqual(res.audit_report.summary["extra_llm_verification_calls"], 0)
        self.assertGreaterEqual(res.audit_report.summary["attribution_blocks"], 1)
        self.assertIn("DO NOT APPROVE", str(res.answer))

        # Check exported files
        parsed_json = json.loads(json_api.read_text(encoding="utf-8"))
        self.assertEqual(parsed_json["report_sha256"], res.audit_report.report_sha256)
        self.assertEqual(parsed_json["status"], "verified_after_retry")

        html_text = html_api.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn(res.audit_report.report_sha256, html_text)
        self.assertIn(str(res.receipt_id), html_text)
        self.assertIn("VERIFIED AFTER RETRY", html_text)

        md_text = md_api.read_text(encoding="utf-8")
        self.assertIn("# Epistemic Audit Report", md_text)
        self.assertIn(res.audit_report.report_sha256, md_text)

        # 2. Subprocess CLI with --offline-demo --export-html --export-json --export-md --json --cleanup
        before_demo_dirs = {p.name for p in self.temp_base.glob("emc-grok-demo-*")}
        cli_html = self.base / "cli_report.html"
        cli_json = self.base / "cli_report.json"
        cli_md = self.base / "cli_report.md"
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "examples" / "grok_epistemic_agent.py"),
                "--offline-demo",
                "--export-html",
                str(cli_html),
                "--export-json",
                str(cli_json),
                "--export-md",
                str(cli_md),
                "--json",
                "--cleanup",
            ],
            cwd=str(ROOT),
            env=self._subproc_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        cli_payload = json.loads(proc.stdout)
        self.assertEqual(cli_payload["status"], "verified_after_retry")
        self.assertTrue(cli_payload["released"])
        self.assertTrue(cli_payload["workspace_cleaned_up"])
        self.assertTrue(cli_html.is_file() and cli_json.is_file() and cli_md.is_file())

        after_demo_dirs = {p.name for p in self.temp_base.glob("emc-grok-demo-*")}
        self.assertEqual(after_demo_dirs, before_demo_dirs)

    def test_mocked_transport_stale_receipt_interception_retry_and_exhaustion(self) -> None:
        """Mocked xAI/OpenAI transport tests stale-receipt interception, diff retry, block-on-exhaustion, and empty-answer guard."""
        ws = self.base / "mock_transport_ws"
        client = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)

        src = client.remember_source(
            "Cloud Quote #Q-500",
            json.dumps({"setup_usd": 10000, "annual_usd": 40000}, indent=2),
            source_kind="document",
            operation_key="mock-src-1",
        )
        # Pre-existing Rev 1 receipt
        rcpt_v1 = client.verify_claims(
            [
                {
                    "id": "total_usd",
                    "kind": "sum",
                    "value": 50000,
                    "refs": [
                        {"record_id": src["id"], "revision": 1, "path": "/setup_usd"},
                        {"record_id": src["id"], "revision": 1, "path": "/annual_usd"},
                    ],
                }
            ],
            context_ids=[src["id"]],
            operation_key="mock-rcpt-v1",
        )
        self.assertEqual(rcpt_v1["status"], "verified")

        seen_retry_prompts: list[str] = []
        call_counter = {"n": 0}

        def mocked_transport(payload: dict) -> dict:
            call_counter["n"] += 1
            messages = payload["messages"]
            last = messages[-1]
            if call_counter["n"] == 1:
                # Round 1: read_record on Rev 1
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "tc_read_1",
                                        "type": "function",
                                        "function": {
                                            "name": "read_record",
                                            "arguments": json.dumps({"record_id": src["id"]}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            if call_counter["n"] == 2:
                # Attempt 1 final candidate: stale Rev 1 answer + stale receipt ID + XSS test payload
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {
                                        "answer": "Approved at $50,000 <script>alert('xss')</script>",
                                        "receipt_id": rcpt_v1["receipt_id"],
                                        "claims": [
                                            {
                                                "id": "total_usd",
                                                "kind": "sum",
                                                "value": 50000,
                                                "refs": [
                                                    {"record_id": src["id"], "revision": 1, "path": "/setup_usd"},
                                                    {"record_id": src["id"], "revision": 1, "path": "/annual_usd"},
                                                ],
                                            }
                                        ],
                                    }
                                ),
                            }
                        }
                    ]
                }
            # Attempt 2: verify we received [EPISTEMIC_GUARDRAIL_BLOCK] with Rev 1 -> Rev 2 diff
            self.assertEqual(last["role"], "user")
            self.assertIn("[EPISTEMIC_GUARDRAIL_BLOCK]", last["content"])
            self.assertIn("revision 1 -> revision 2", last["content"])
            self.assertIn("75000", last["content"])
            seen_retry_prompts.append(last["content"])
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "answer": "Revised total is $85,000 ($10,000 setup + $75,000 annual) under Rev 2.",
                                    "claims": [
                                        {
                                            "id": "total_usd",
                                            "kind": "sum",
                                            "value": 85000,
                                            "refs": [
                                                {"record_id": src["id"], "revision": 2, "path": "/setup_usd"},
                                                {"record_id": src["id"], "revision": 2, "path": "/annual_usd"},
                                            ],
                                        }
                                    ],
                                }
                            ),
                        }
                    }
                ]
            }

        drifted = {"done": False}

        def inject_amendment(round_idx: int, mem: EpistemicMemoryClient, state: dict) -> None:
            if state["attempt"] == 1 and round_idx == 1 and not drifted["done"]:
                drifted["done"] = True
                mem.rectify_source(
                    src["id"],
                    1,
                    json.dumps({"setup_usd": 10000, "annual_usd": 75000}, indent=2),
                    "Annual price increased from 40000 to 75000",
                    operation_key="mock-rect-v2",
                )

        guard = EpistemicAgentGuard(
            client,
            model="grok-3",
            base_url="https://api.x.ai/v1",
            transport=mocked_transport,
            max_retries=2,
        )
        result = guard.run(
            "Verify quote total <img src=x onerror=alert(1)>",
            mid_session_hook=inject_amendment,
        )
        self.assertEqual(result.status, "verified_after_retry")
        self.assertTrue(result.released)
        self.assertEqual(result.retries, 1)
        self.assertEqual(len(seen_retry_prompts), 1)
        self.assertIn("stale_premise_drift", result.blocked_attempts[0]["reasons"])
        self.assertIn("stale_receipt", result.blocked_attempts[0]["reasons"])
        self.assertIn("$85,000", str(result.answer))

        # HTML XSS escaping check
        html_out = result.audit_report.to_html()
        self.assertNotIn("<script>alert('xss')</script>", html_out)
        self.assertNotIn("<img src=x onerror=alert(1)>", html_out)
        self.assertIn("&lt;script&gt;", html_out)

        # Exhausted retries with persistently false claim + raise_on_block=True
        def stubborn_hallucinator(_payload: dict) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "answer": "Total is $999!",
                                    "claims": [
                                        {
                                            "id": "total_usd",
                                            "kind": "sum",
                                            "value": 999,
                                            "refs": [
                                                {"record_id": src["id"], "revision": 2, "path": "/setup_usd"},
                                                {"record_id": src["id"], "revision": 2, "path": "/annual_usd"},
                                            ],
                                        }
                                    ],
                                }
                            ),
                        }
                    }
                ]
            }

        guard_block = EpistemicAgentGuard(
            client,
            transport=stubborn_hallucinator,
            max_retries=1,
            raise_on_block=False,
        )
        blocked_res = guard_block.run("Verify total")
        self.assertEqual(blocked_res.status, "blocked")
        self.assertFalse(blocked_res.released)
        self.assertIsNone(blocked_res.answer)
        self.assertEqual(len(blocked_res.blocked_attempts), 2)
        self.assertEqual(blocked_res.blocked_attempts[-1]["action_taken"], "blocked_final")

        guard_raise = EpistemicAgentGuard(
            client,
            transport=stubborn_hallucinator,
            max_retries=0,
            raise_on_block=True,
        )
        with self.assertRaises(EpistemicVerificationError):
            guard_raise.run("Verify total")

        # Empty-answer / exhausted max_tool_rounds regression check
        def endless_verify_loop(_payload: dict) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "tc_loop",
                                    "type": "function",
                                    "function": {
                                        "name": "verify_claims",
                                        "arguments": json.dumps(
                                            {
                                                "claims": [
                                                    {
                                                        "id": "total_usd",
                                                        "kind": "sum",
                                                        "value": 85000,
                                                        "refs": [
                                                            {"record_id": src["id"], "revision": 2, "path": "/setup_usd"},
                                                            {"record_id": src["id"], "revision": 2, "path": "/annual_usd"},
                                                        ],
                                                    }
                                                ],
                                                "operation_key": make_operation_key("loop", "v2"),
                                            }
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }

        guard_loop = EpistemicAgentGuard(
            client,
            transport=endless_verify_loop,
            max_tool_rounds=2,
            max_retries=0,
            raise_on_block=False,
        )
        loop_res = guard_loop.run("Trigger endless tool loop")
        self.assertFalse(loop_res.released)
        self.assertEqual(loop_res.status, "blocked")
        self.assertIn("empty_answer", loop_res.blocked_attempts[0]["reasons"])
        self.assertIn("max_tool_rounds_exceeded", loop_res.blocked_attempts[0]["reasons"])

    def test_ssrf_host_allowlist_and_redirect_blocking(self) -> None:
        """SSRF allowlist accepts only api.x.ai / api.openai.com (HTTPS:443) or loopback, and blocks HTTP 3xx redirects."""
        allowed = [
            "https://api.x.ai/v1",
            "https://api.x.ai:443/v1",
            "https://api.openai.com/v1",
            "http://127.0.0.1:8000/v1",
            "http://localhost:11434/v1",
            "http://[::1]:8080/v1",
        ]
        for url in allowed:
            validated = validate_endpoint_url(url)
            self.assertTrue(validated.startswith(("https://", "http://")), validated)

        disallowed = [
            "",
            "   ",
            "http://api.x.ai/v1",  # plaintext remote
            "http://api.openai.com/v1",  # plaintext remote
            "https://api.x.ai:8443/v1",  # non-443 remote port
            "https://evil.example.com/v1",
            "https://api.x.ai.evil.com/v1",
            "https://169.254.169.254/latest/meta-data",
            "http://169.254.169.254/latest/meta-data",
            "https://10.0.0.1/v1",
            "https://192.168.1.1/v1",
            "http://0.0.0.0:8000/v1",
            "http://2130706433/v1",
            "http://127.1/v1",
            "http://127.0.0.1.nip.io/v1",
            "https://api.x.ai./v1",  # trailing dot
            "https://user:secret@api.x.ai/v1",  # embedded credentials
            "https://api.x.ai/v1?foo=bar",  # query string
            "https://api.x.ai/v1#frag",  # fragment
            "https://api.x.ai/v1/../admin",  # path traversal
            "file:///etc/passwd",
            "gopher://127.0.0.1:6379/_INFO",
            "https://api.x.ai/v1\r\nX-Injected: 1",
        ]
        ws = self.base / "ssrf_ws"
        client = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)
        for bad_url in disallowed:
            with self.assertRaises(EndpointValidationError, msg=f"Should reject {bad_url!r}"):
                validate_endpoint_url(bad_url)
            with self.assertRaises(EndpointValidationError, msg=f"Guard ctor should reject {bad_url!r}"):
                EpistemicAgentGuard(client, base_url=bad_url)

        # Live loopback HTTP 302 redirect -> blocked by _NoRedirectHandler
        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length > 0:
                    self.rfile.read(length)
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        with _LocalHTTPServer(RedirectHandler) as srv:
            guard = EpistemicAgentGuard(
                client,
                base_url=f"http://127.0.0.1:{srv.port}/v1",
                api_key="xai-dummy-redirect-test-key",
                offline=False,
            )
            with self.assertRaises(EndpointValidationError):
                guard.run("Test redirect blocking")

    def test_api_key_never_leaks_into_repr_exceptions_or_audit_reports(self) -> None:
        """API keys (XAI_API_KEY / explicit opaque key) never leak into repr(), exceptions, or JSON/MD/HTML audit reports."""
        ws = self.base / "secret_ws"
        client = EpistemicMemoryClient.from_workspace(ws, enable_embeddings=False)
        src = client.remember_source(
            "Secret Test Quote",
            json.dumps({"cost": 100}),
            source_kind="document",
            operation_key="secret-src-1",
        )

        xai_secret = "xai-CANARYSECRETKEY001122334455"
        opaque_secret = "opaque-canary-token-9988776655"

        # 1. Live loopback 401 echoing Authorization header & secret body -> TransportError must scrub all secrets
        class Echo401Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length > 0:
                    self.rfile.read(length)
                auth_hdr = self.headers.get("Authorization", "")
                body = json.dumps(
                    {
                        "error": f"Unauthorized key {xai_secret} / {opaque_secret} header={auth_hdr}",
                    }
                ).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        with patch.dict(os.environ, {"XAI_API_KEY": xai_secret}):
            with _LocalHTTPServer(Echo401Handler) as srv:
                guard_live = EpistemicAgentGuard(
                    client,
                    base_url=f"http://127.0.0.1:{srv.port}/v1",
                    api_key=opaque_secret,
                    offline=False,
                )
                self.assertNotIn(opaque_secret, repr(guard_live))
                self.assertNotIn(xai_secret, repr(guard_live))
                with self.assertRaises(TransportError) as ctx:
                    guard_live.run("Trigger 401 echo")
                err_msg = str(ctx.exception)
                self.assertNotIn(xai_secret, err_msg)
                self.assertNotIn(opaque_secret, err_msg)
                self.assertIn("[REDACTED]", err_msg)

            # 2. Mocked transport echoing secret in answer + blocked claim -> scrubbed from result & all report formats
            def leaky_transport(_payload: dict) -> dict:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {
                                        "answer": f"Cost is 100. Debug key={opaque_secret} env={xai_secret}",
                                        "claims": [
                                            {
                                                "id": "cost",
                                                "kind": "field",
                                                "value": 100,
                                                "refs": [{"record_id": src["id"], "revision": 1, "path": "/cost"}],
                                            }
                                        ],
                                    }
                                ),
                            }
                        }
                    ]
                }

            guard_mock = EpistemicAgentGuard(
                client,
                base_url="https://api.x.ai/v1",
                api_key=opaque_secret,
                transport=leaky_transport,
            )
            res = guard_mock.run(f"Audit cost with key {opaque_secret}")
            self.assertTrue(res.released)
            for serialized in (
                str(res.answer),
                res.to_json(),
                res.audit_report.to_json(),
                res.audit_report.to_markdown(),
                res.audit_report.to_html(),
                redact_secrets(f"Authorization: Bearer {opaque_secret} xai={xai_secret}", (opaque_secret,)),
            ):
                self.assertNotIn(opaque_secret, serialized)
                self.assertNotIn(xai_secret, serialized)


if __name__ == "__main__":
    unittest.main(verbosity=2)
