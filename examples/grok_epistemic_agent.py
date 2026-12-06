#!/usr/bin/env python3
"""Runnable 1-Command CLI Demo for EpistemicAgentGuard (xAI Grok / OpenAI-Compatible).

Demonstrates why Epistemic Memory Core beats standard RAG/memory tools:
  1. Seeds a governed workspace with primary sources (JSON quote + committee minutes),
     derived Rev 1 viability memo, and a cryptographic `lab-assurance-2` receipt.
  2. Runs `EpistemicAgentGuard` in either:
     - `--offline-demo`: Deterministic zero-API-key Grok simulation (finishes in < 2s), OR
     - `--live --model grok-3`: Live xAI Grok (`https://api.x.ai/v1`) or OpenAI-compatible
       endpoint using `XAI_API_KEY` / `OPENAI_API_KEY` over strict TLS + host allowlist.
  3. Demonstrates live interception of:
     - Cross-speaker misattribution (`atribuicao.py` firewall -> ATTRIBUTION_FIREWALL_BLOCKED),
     - Mid-session premise drift (`rectify_source` Rev 1 -> Rev 2) & Stale-on-Write cascade,
     - Blocked stale candidate answer + automatic lineage-grounded retry with unified diff,
     - Fresh Rev 2 `lab-assurance-2` verification & tamper-evident Audit Report export
       (JSON, Markdown, and zero-dependency dark-mode HTML).

Quickstart (zero API keys):
    python examples/grok_epistemic_agent.py --offline-demo
    python examples/grok_epistemic_agent.py --offline-demo --export-html testes_temporarios/grok_audit.html --cleanup

Live xAI Grok:
    XAI_API_KEY=... python examples/grok_epistemic_agent.py --live --model grok-3 --export-html testes_temporarios/grok_live.html --cleanup
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from apps.agent_memory_sdk.client import EpistemicMemoryClient
from apps.agent_memory_sdk.grok_guard import (
    DEFAULT_DEMO_PROMPT,
    DEFAULT_MODEL,
    DEFAULT_XAI_BASE_URL,
    EpistemicAgentGuard,
    EpistemicGuardError,
    GuardResult,
    run_offline_grok_demo,
    seed_offline_demo_workspace,
)


def _authorize_disposable_dir(run_dir: Path) -> str | None:
    previous = os.environ.get("EMC_AUTHORIZED_ROOTS")
    resolved = str(run_dir.resolve())
    entries = [p.strip() for p in (previous or "").split(os.pathsep) if p.strip()]
    if resolved not in entries:
        entries.append(resolved)
    os.environ["EMC_AUTHORIZED_ROOTS"] = os.pathsep.join(entries)
    return previous


def _restore_authorized_roots(previous: str | None) -> None:
    if previous is None:
        os.environ.pop("EMC_AUTHORIZED_ROOTS", None)
    else:
        os.environ["EMC_AUTHORIZED_ROOTS"] = previous


def _render_console_summary(
    result: GuardResult,
    *,
    exported: dict[str, str],
    workspace_info: str,
    cleaned_up: bool,
) -> str:
    rep = result.audit_report
    s = rep.summary
    lines: list[str] = [
        "=" * 78,
        "  EPISTEMIC MEMORY CORE :: EpistemicAgentGuard (xAI Grok / OpenAI-Compatible)",
        "=" * 78,
        f"  Mode       : {rep.mode} | Model: {rep.model}",
        f"  Endpoint   : {rep.provider_endpoint}",
        f"  Status     : {result.status.upper()} (released={result.released})",
        f"  Session ID : {rep.session_id} | Elapsed: {s.get('elapsed_ms', 0.0)} ms",
        f"  Workspace  : {workspace_info} (cleaned_up={cleaned_up})",
        "-" * 78,
        "  INTERCEPTION & VERIFICATION METRICS (0 extra LLM calls for verification)",
        f"    Model calls               : {s.get('total_model_calls', 0)}",
        f"    Tool calls intercepted    : {s.get('total_tool_calls', 0)}",
        f"    Attribution blocks        : {s.get('attribution_blocks', 0)}",
        f"    Premise drifts caught     : {s.get('stale_drifts_intercepted', 0)}",
        f"    Blocked attempts          : {s.get('blocked_attempts_count', 0)}",
        f"    Auto-retries with diff    : {s.get('retries_triggered', 0)}",
        f"    Verified claims (Rev 2)   : {s.get('verified_claims_count', 0)}",
    ]

    if result.blocked_attempts:
        lines.append("-" * 78)
        lines.append("  BLOCKED HALLUCINATION / STALE-DRIFT TRACE")
        for blk in result.blocked_attempts:
            reasons = ", ".join(blk.get("reasons", []))
            lines.append(f"    [BLOCKED Attempt #{blk.get('attempt')}] reasons=[{reasons}] action={blk.get('action_taken')}")
            preview = str(blk.get("blocked_answer_preview") or "").replace("\n", " ")
            if len(preview) > 150:
                preview = preview[:147] + "..."
            lines.append(f"      Blocked draft : {preview}")
            for drift in blk.get("drifted_sources", []):
                lines.append(
                    f"      Source drift  : {drift.get('title')} "
                    f"(rev {drift.get('old_revision')} -> rev {drift.get('new_revision')})"
                )
                for diff_line in (drift.get("diff") or [])[:12]:
                    if diff_line.startswith(("+", "-", "@@")):
                        lines.append(f"        {diff_line}")

    blast = rep.blast_radius
    lines.extend(
        [
            "-" * 78,
            "  BLAST RADIUS & CRYPTOGRAPHIC RECEIPTS (lab-assurance-2)",
            f"    Active downstream         : {len(blast.get('active_downstream', []))}",
            f"    Suspended (stale cascade) : {len(blast.get('suspended_downstream', []))}",
            f"    Verified receipts         : {len(blast.get('verified_receipt_ids', []))}",
            f"    Stale receipts            : {len(blast.get('stale_receipt_ids', []))}",
            f"    Final receipt ID          : {result.receipt_id or 'none'}",
            f"    Manifest anchor           : {result.manifest_anchor or 'none'}",
            f"    Report SHA-256            : {rep.report_sha256}",
            "-" * 78,
            "  FINAL VERIFIED ANSWER",
            f"    {result.answer or '[BLOCKED — no verified answer released]'}",
        ]
    )
    if exported:
        lines.append("-" * 78)
        lines.append("  EXPORTED AUDIT REPORTS")
        for fmt, out_path in exported.items():
            lines.append(f"    {fmt.upper():8s} : {out_path}")
    lines.append("=" * 78)
    return "\n".join(lines)


def _run_live_session(
    workspace_dir: Path,
    *,
    model: str,
    base_url: str,
    prompt: str,
    enable_embeddings: bool,
    html_path: str | None,
    json_path: str | None,
    md_path: str | None,
) -> tuple[GuardResult, dict[str, str]]:
    enforce_access = "CEREBRO_PESSOAL_ACESSO" in os.environ
    client = EpistemicMemoryClient.from_workspace(
        workspace_dir,
        enable_embeddings=enable_embeddings,
        require_access_env=True if enforce_access else None,
    )
    seed_offline_demo_workspace(client)
    guard = EpistemicAgentGuard(
        client,
        model=model,
        base_url=base_url,
        offline=False,
        max_retries=2,
        strict_verification=True,
        enforce_attribution=True,
    )
    result = guard.run(prompt, operation_prefix="grok-live")
    exported = guard.export_report(
        result,
        json_path=json_path,
        html_path=html_path,
        markdown_path=md_path,
    )
    return result, exported


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "EpistemicAgentGuard CLI demo for xAI Grok & OpenAI-compatible APIs "
            "(deterministic zero-key --offline-demo or --live mode)."
        )
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--offline-demo",
        action="store_true",
        help="Run the deterministic zero-API-key Grok guardrail simulation (default if --live is not set).",
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Call live xAI Grok / OpenAI-compatible API (requires XAI_API_KEY or OPENAI_API_KEY).",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Model name for live mode (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_XAI_BASE_URL,
        help=f"Allowlisted API base URL (default: {DEFAULT_XAI_BASE_URL}).",
    )
    parser.add_argument(
        "--prompt",
        default=DEFAULT_DEMO_PROMPT,
        help="Custom audit prompt (used in --live mode).",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help=(
            "Optional parent directory for the disposable workspace (emc-grok-demo-*). "
            "Defaults to testes_temporarios/."
        ),
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Remove the disposable emc-grok-demo-* workspace directory after execution.",
    )
    parser.add_argument(
        "--keep-workspace",
        action="store_true",
        help="Preserve the disposable workspace under testes_temporarios/ when --workspace is omitted.",
    )
    parser.add_argument(
        "--export-html",
        default=None,
        help="Write a self-contained dark-mode HTML Epistemic Audit Report to this file path.",
    )
    parser.add_argument(
        "--export-json",
        default=None,
        help="Write the full JSON Epistemic Audit Report to this file path.",
    )
    parser.add_argument(
        "--export-md",
        default=None,
        help="Write the Markdown Epistemic Audit Report to this file path.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Print the structured JSON GuardResult + EpistemicAuditReport to stdout.",
    )
    parser.add_argument(
        "--no-embeddings",
        action="store_true",
        help="Disable local ONNX embeddings (lexical + graph retrieval only; faster cold start).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    use_live = bool(args.live)
    enable_embeddings = False if args.no_embeddings or not use_live else True

    if args.workspace is None:
        in_repo = (REPO_ROOT / "src" / "nucleo.py").is_file()
        parent_base = (REPO_ROOT / "testes_temporarios") if in_repo else Path(tempfile.gettempdir())
        parent_base.mkdir(parents=True, exist_ok=True)
        auto_cleanup = (not args.keep_workspace) or bool(args.cleanup)
    else:
        ws_raw = Path(args.workspace)
        if ws_raw.is_symlink():
            print("Error: --workspace cannot be a symlink.", file=sys.stderr)
            return 2
        parent_base = ws_raw.resolve()
        if parent_base.exists() and not parent_base.is_dir():
            print("Error: --workspace exists and is not a directory.", file=sys.stderr)
            return 2
        parent_base.mkdir(parents=True, exist_ok=True)
        auto_cleanup = bool(args.cleanup)

    run_dir = Path(tempfile.mkdtemp(prefix="emc-grok-demo-", dir=parent_base)).resolve()
    prev_auth = _authorize_disposable_dir(run_dir)
    exported: dict[str, str] = {}
    cleaned_up = False
    try:
        if use_live:
            result, exported = _run_live_session(
                run_dir,
                model=args.model,
                base_url=args.base_url,
                prompt=args.prompt,
                enable_embeddings=enable_embeddings,
                html_path=args.export_html,
                json_path=args.export_json,
                md_path=args.export_md,
            )
        else:
            result = run_offline_grok_demo(
                run_dir,
                enable_embeddings=False,
                html_path=args.export_html,
                json_path=args.export_json,
                markdown_path=args.export_md,
            )
            if args.export_html:
                exported["html"] = str(Path(args.export_html).resolve())
            if args.export_json:
                exported["json"] = str(Path(args.export_json).resolve())
            if args.export_md:
                exported["markdown"] = str(Path(args.export_md).resolve())
    except EpistemicGuardError as exc:
        print(f"EpistemicAgentGuard error: {exc}", file=sys.stderr)
        return 1
    finally:
        _restore_authorized_roots(prev_auth)
        if (
            auto_cleanup
            and run_dir.exists()
            and not run_dir.is_symlink()
            and run_dir.parent == parent_base.resolve()
            and run_dir.name.startswith("emc-grok-demo-")
        ):
            shutil.rmtree(run_dir)
            cleaned_up = True

    if args.output_json:
        payload: dict[str, Any] = result.to_dict()
        payload["workspace"] = run_dir.as_posix()
        payload["workspace_cleaned_up"] = cleaned_up
        if exported:
            payload["exported_reports"] = exported
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            _render_console_summary(
                result,
                exported=exported,
                workspace_info=run_dir.as_posix(),
                cleaned_up=cleaned_up,
            )
        )
    return 0 if result.released else 1


if __name__ == "__main__":
    raise SystemExit(main())
