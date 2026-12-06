"""Self-Verifying Epistemic Guardrail Middleware & Agent Loop for xAI Grok / OpenAI-Compatible APIs.

Provides zero-extra-dependency epistemic enforcement over ``EpistemicMemoryClient``:
- Strict TLS + explicit host allowlist (``api.x.ai``, ``api.openai.com``, or explicit loopback
  ``127.0.0.1`` / ``localhost`` / ``::1``) with HTTP redirects disabled to prevent SSRF;
- Automatic secret redaction so API keys (``XAI_API_KEY``, ``OPENAI_API_KEY``) never leak into
  logs, raised exceptions, or generated audit reports;
- Deterministic ``lab-assurance-2`` claim verification (``field``, ``sum``, ``chain``) and
  speaker attribution checks (``atribuicao.py``) before releasing model answers;
- Automatic mid-session premise-drift & stale-receipt detection: blocks stale or hallucinated
  completions and triggers a lineage-grounded retry with explicit unified diff context
  (``old_revision -> new_revision``) and blast-radius suspension trace;
- Self-contained, zero-dependency Epistemic Audit Report in JSON, Markdown, and dark-mode HTML;
- Deterministic zero-API-key offline simulation mode alongside live xAI Grok / OpenAI transport.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import difflib
import hashlib
import html as html_lib
import json
import os
from pathlib import Path
import re
import ssl
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from .client import EpistemicMemoryClient, ErrorCode, make_operation_key

DEFAULT_XAI_BASE_URL = "https://api.x.ai/v1"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "grok-3"

ALLOWED_REMOTE_HOSTS: frozenset[str] = frozenset({"api.x.ai", "api.openai.com"})
ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_RESPONSE_BYTES = 2_097_152

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "authorization",
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "bearer",
    "xai_key",
    "openai_key",
    "private_key",
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"',;\}]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\bxai-[A-Za-z0-9_\-]{6,}\b"), "[REDACTED]"),
    (re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_\-]{6,}\b"), "[REDACTED]"),
    (
        re.compile(r"(?i)((?:xai|openai|api)_?key\s*[:=]\s*['\"]?)[^\s'\",;\}]+"),
        r"\1[REDACTED]",
    ),
)

_DEFAULT_SYSTEM_PROMPT = (
    "You are an epistemic auditing assistant bound to Epistemic Memory Core.\n"
    "Rules:\n"
    "1. Ground every factual, numeric, and dependency claim in primary sources from the governed vault "
    "using `recall_context`, `read_record`, and `blast_radius`.\n"
    "2. Never rely on suspended (`needs_revalidation`) derived records or stale receipts.\n"
    "3. Verify objective claims (`field`, `sum`, `chain`) with `verify_claims` against current primary "
    "source revisions (`lab-assurance-2`) before finalizing your answer.\n"
    "4. Preserve strict speaker attribution: never swap metrics or statements between people.\n"
    "5. When finishing, return a JSON object with keys: `answer` (string), `claims` (optional list of "
    "lab-assurance-2 claim objects), `citations` (optional list of {record_id, revision, quote}), "
    "and `receipt_id` (optional 64-char SHA-256 receipt ID from `verify_claims`)."
)

TransportCallable = Callable[[dict[str, Any]], dict[str, Any]]


class EpistemicGuardError(RuntimeError):
    """Base exception for epistemic guardrail failures (secret-redacted)."""


class EndpointValidationError(EpistemicGuardError, ValueError):
    """Raised when an API endpoint URL violates host allowlist, TLS, or SSRF rules."""


class TransportError(EpistemicGuardError):
    """Raised when an upstream LLM transport call fails or returns malformed output."""


class EpistemicVerificationError(EpistemicGuardError):
    """Raised when strict epistemic verification fails and ``raise_on_block=True``."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_canonical(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _collect_env_secrets() -> list[str]:
    secrets_list: list[str] = []
    for var_name in ("XAI_API_KEY", "OPENAI_API_KEY", "EMC_GATEWAY_TOKEN"):
        val = os.environ.get(var_name, "").strip()
        if len(val) >= 4:
            secrets_list.append(val)
    return secrets_list


def redact_secrets(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Scrubs explicit secrets and common API key / Bearer token patterns from text."""
    if not isinstance(text, str) or not text:
        return "" if text is None else str(text)
    out = text
    candidates = [s for s in (*extra_secrets, *_collect_env_secrets()) if isinstance(s, str) and len(s) >= 4]
    for secret in sorted(set(candidates), key=len, reverse=True):
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def _sanitize_for_audit(value: Any, extra_secrets: Sequence[str] = ()) -> Any:
    """Recursively redacts secrets and sensitive header keys before audit serialization."""
    if isinstance(value, str):
        return redact_secrets(value, extra_secrets)
    if isinstance(value, Mapping):
        clean: dict[str, Any] = {}
        for k, v in value.items():
            key_str = redact_secrets(str(k), extra_secrets)
            lowered = key_str.lower().replace("-", "_")
            if lowered == "token" or any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS):
                clean[key_str] = "[REDACTED]"
            else:
                clean[key_str] = _sanitize_for_audit(v, extra_secrets)
        return clean
    if isinstance(value, list):
        return [_sanitize_for_audit(item, extra_secrets) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_for_audit(item, extra_secrets) for item in value]
    return value


def validate_endpoint_url(url: str) -> str:
    """Validates an LLM endpoint URL against strict TLS and explicit SSRF allowlist rules.

    Allowed hosts:
    - Remote (HTTPS only, port 443): ``api.x.ai``, ``api.openai.com``
    - Loopback (HTTP or HTTPS, valid port): ``127.0.0.1``, ``localhost``, ``::1``
    """
    if not isinstance(url, str) or not url.strip():
        raise EndpointValidationError("Endpoint URL must be a non-empty string.")
    cleaned = url.strip()
    if re.search(r"[\x00-\x1f\x7f\s\\]", cleaned):
        raise EndpointValidationError("Endpoint URL contains disallowed whitespace, control characters, or backslashes.")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise EndpointValidationError(f"Disallowed URL scheme: {scheme!r} (only https, or http on loopback).")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise EndpointValidationError("Embedded credentials/userinfo in endpoint URL are forbidden.")
    if parsed.query or parsed.fragment:
        raise EndpointValidationError("Query strings and fragments are not permitted in endpoint base URLs.")

    host = (parsed.hostname or "").lower()
    if not host:
        raise EndpointValidationError("Endpoint URL must include an explicit hostname.")

    # Reject raw netloc tricks such as trailing dots or malformed host literals
    raw_host_part = parsed.netloc
    if raw_host_part.startswith("["):
        bracket_end = raw_host_part.find("]")
        if bracket_end == -1:
            raise EndpointValidationError("Malformed IPv6 bracketed hostname.")
        raw_host_only = raw_host_part[1:bracket_end].lower()
    else:
        raw_host_only = raw_host_part.split(":", 1)[0].lower()
    if raw_host_only != host or raw_host_only.endswith("."):
        raise EndpointValidationError(f"Non-canonical hostname rejected: {raw_host_only!r}.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise EndpointValidationError("Invalid port in endpoint URL.") from exc

    if host in ALLOWED_REMOTE_HOSTS:
        if scheme != "https":
            raise EndpointValidationError(
                f"Remote allowlisted host {host!r} requires strict HTTPS (got {scheme!r})."
            )
        if port is not None and port != 443:
            raise EndpointValidationError(
                f"Remote allowlisted host {host!r} only permits default HTTPS port 443 (got {port})."
            )
    elif host in ALLOWED_LOOPBACK_HOSTS:
        if port is not None and not (1 <= port <= 65535):
            raise EndpointValidationError(f"Invalid loopback port: {port}.")
    else:
        raise EndpointValidationError(
            f"Host {host!r} is not in the explicit SSRF allowlist "
            f"({', '.join(sorted(ALLOWED_REMOTE_HOSTS | ALLOWED_LOOPBACK_HOSTS))})."
        )

    path_segments = [seg for seg in parsed.path.split("/") if seg]
    if any(seg in (".", "..") for seg in path_segments):
        raise EndpointValidationError("Path traversal segments are forbidden in endpoint URL.")

    normalized_path = "/" + "/".join(path_segments) if path_segments else ""
    host_display = f"[{host}]" if ":" in host else host
    port_display = ""
    if port is not None and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        port_display = f":{port}"
    return f"{scheme}://{host_display}{port_display}{normalized_path}"


def _resolve_completions_url(base_url: str) -> str:
    validated_base = validate_endpoint_url(base_url)
    if validated_base.endswith("/chat/completions"):
        return validated_base
    return validate_endpoint_url(f"{validated_base}/chat/completions")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Blocks all HTTP 3xx redirects to prevent redirect-based SSRF bypasses."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise EndpointValidationError(
            f"HTTP redirect ({code}) blocked by SSRF policy: redirects are disabled."
        )


def _build_strict_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _build_safe_opener(scheme: str) -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    if scheme == "http":
        opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler(context=_build_strict_ssl_context()))
    opener.add_handler(_NoRedirectHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    return opener


def _extract_json_envelope(text: str) -> dict[str, Any] | None:
    """Attempts to extract a structured JSON response envelope from model content."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    candidates: list[str] = [stripped]
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())
    for raw in candidates:
        if not (raw.startswith("{") and raw.endswith("}")):
            continue
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict) and (
            "answer" in parsed or "claims" in parsed or "receipt_id" in parsed
        ):
            return parsed
    return None


@dataclass(frozen=True)
class EpistemicAuditReport:
    """Self-contained, tamper-evident epistemic audit report (JSON + Markdown + dark-mode HTML)."""

    report_format: str
    session_id: str
    generated_at: str
    model: str
    provider_endpoint: str
    mode: str
    status: str
    released: bool
    prompt: str
    final_answer: str | None
    final_receipt_id: str | None
    final_manifest_anchor: str | None
    final_receipt_sha256: str | None
    summary: dict[str, Any]
    receipts: list[dict[str, Any]]
    premise_drifts: list[dict[str, Any]]
    blast_radius: dict[str, Any]
    blocked_attempts: list[dict[str, Any]]
    timeline: list[dict[str, Any]]
    report_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_format": self.report_format,
            "session_id": self.session_id,
            "generated_at": self.generated_at,
            "model": self.model,
            "provider_endpoint": self.provider_endpoint,
            "mode": self.mode,
            "status": self.status,
            "released": self.released,
            "prompt": self.prompt,
            "final_answer": self.final_answer,
            "final_receipt_id": self.final_receipt_id,
            "final_manifest_anchor": self.final_manifest_anchor,
            "final_receipt_sha256": self.final_receipt_sha256,
            "summary": copy.deepcopy(self.summary),
            "receipts": copy.deepcopy(self.receipts),
            "premise_drifts": copy.deepcopy(self.premise_drifts),
            "blast_radius": copy.deepcopy(self.blast_radius),
            "blocked_attempts": copy.deepcopy(self.blocked_attempts),
            "timeline": copy.deepcopy(self.timeline),
            "report_sha256": self.report_sha256,
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)

    def to_markdown(self) -> str:
        s = self.summary
        lines: list[str] = [
            "# Epistemic Audit Report",
            "",
            f"- **Status:** `{self.status}` (`released={self.released}`)",
            f"- **Model:** `{self.model}` ({self.mode})",
            f"- **Endpoint:** `{self.provider_endpoint}`",
            f"- **Session ID:** `{self.session_id}`",
            f"- **Generated At:** `{self.generated_at}`",
            f"- **Report SHA-256:** `{self.report_sha256}`",
            "",
            "## Verification Metrics",
            "",
            "| Metric | Value |",
            "| --- | ---: |",
            f"| Model Calls | {s.get('total_model_calls', 0)} |",
            f"| Tool Calls Intercepted | {s.get('total_tool_calls', 0)} |",
            f"| Retries Triggered | {s.get('retries_triggered', 0)} |",
            f"| Blocked Attempts | {s.get('blocked_attempts_count', 0)} |",
            f"| Stale Premise Drifts Caught | {s.get('stale_drifts_intercepted', 0)} |",
            f"| Attribution Firewall Blocks | {s.get('attribution_blocks', 0)} |",
            f"| Verified Claims (`lab-assurance-2`) | {s.get('verified_claims_count', 0)} |",
            f"| Extra LLM Calls for Verification | {s.get('extra_llm_verification_calls', 0)} |",
            f"| Elapsed Time (ms) | {s.get('elapsed_ms', 0.0)} |",
            "",
            "## Final Verified Answer",
            "",
            self.final_answer if self.final_answer is not None else "_Blocked — no verified answer released._",
            "",
        ]
        if self.final_receipt_id:
            lines.extend(
                [
                    f"- **Final Receipt ID:** `{self.final_receipt_id}`",
                    f"- **Manifest Anchor:** `{self.final_manifest_anchor or 'n/a'}`",
                    f"- **Receipt SHA-256:** `{self.final_receipt_sha256 or 'n/a'}`",
                    "",
                ]
            )

        lines.extend(["## Blocked Hallucination & Stale Interception Trace", ""])
        if not self.blocked_attempts:
            lines.append("_No blocked attempts recorded._")
        else:
            for item in self.blocked_attempts:
                reasons = ", ".join(item.get("reasons", [])) or "unspecified"
                lines.append(
                    f"### Attempt #{item.get('attempt')} — BLOCKED (`{reasons}`)"
                )
                lines.append("")
                lines.append(f"- **Action Taken:** `{item.get('action_taken')}`")
                if item.get("claim_errors"):
                    lines.append(f"- **Claim Errors:** `{', '.join(item['claim_errors'])}`")
                if item.get("stale_receipt_ids"):
                    lines.append(f"- **Stale Receipts:** `{', '.join(item['stale_receipt_ids'])}`")
                if item.get("attribution_findings"):
                    lines.append(
                        f"- **Attribution Findings:** `{'; '.join(item['attribution_findings'])}`"
                    )
                preview = item.get("blocked_answer_preview") or ""
                if preview:
                    lines.extend(["", "**Blocked Output:**", f"> {preview}", ""])
                for drift in item.get("drifted_sources", []):
                    lines.append(
                        f"**Source Drift:** `{drift.get('title')}` (`{drift.get('record_id')}`) "
                        f"rev `{drift.get('old_revision')}` -> `{drift.get('new_revision')}`"
                    )
                    diff_lines = drift.get("diff") or []
                    if diff_lines:
                        lines.append("```diff")
                        lines.extend(diff_lines)
                        lines.append("```")
                    lines.append("")

        lines.extend(["## Cryptographic Receipts (`lab-assurance-2`)", ""])
        if not self.receipts:
            lines.append("_No receipts issued._")
        else:
            lines.append("| Receipt ID | Status at Issue | Current Status | Claims | Manifest Anchor |")
            lines.append("| --- | --- | --- | ---: | --- |")
            for rec in self.receipts:
                rid = str(rec.get("receipt_id", ""))
                anchor = str(rec.get("manifest_anchor") or "")
                lines.append(
                    f"| `{rid[:16]}...` | `{rec.get('status_at_issue')}` | `{rec.get('current_status')}` "
                    f"| {len(rec.get('claims', []))} | `{anchor[:16]}...` |"
                )
            lines.append("")

        lines.extend(["## Blast Radius (Stale-on-Write Cascade)", ""])
        active_items = self.blast_radius.get("active_downstream", [])
        suspended_items = self.blast_radius.get("suspended_downstream", [])
        lines.append(
            f"- **Active Downstream:** {len(active_items)} | "
            f"**Suspended (`needs_revalidation`):** {len(suspended_items)} | "
            f"**Verified Receipts:** {len(self.blast_radius.get('verified_receipt_ids', []))} | "
            f"**Stale Receipts:** {len(self.blast_radius.get('stale_receipt_ids', []))}"
        )
        lines.append("")
        if suspended_items:
            lines.append("| Suspended Record | Type | Rev | Validity |")
            lines.append("| --- | --- | ---: | --- |")
            for node in suspended_items:
                lines.append(
                    f"| {node.get('title')} (`{str(node.get('id', ''))[:8]}`) | "
                    f"`{node.get('record_type')}` | {node.get('revision')} | `{node.get('validity')}` |"
                )
            lines.append("")

        return "\n".join(lines).strip() + "\n"

    def to_html(self) -> str:
        """Renders a self-contained, zero-external-dependency dark-mode HTML5 audit report."""
        esc = html_lib.escape
        s = self.summary

        if self.status in ("verified", "verified_after_retry") and self.released:
            badge_cls = "badge-ok"
            badge_label = "VERIFIED AFTER RETRY" if self.status == "verified_after_retry" else "VERIFIED"
        else:
            badge_cls = "badge-err"
            badge_label = "BLOCKED"

        def _render_diff(diff_lines: Sequence[str]) -> str:
            if not diff_lines:
                return "<div class='muted'>No textual diff available.</div>"
            rendered: list[str] = []
            for raw_line in diff_lines:
                line = esc(str(raw_line), quote=True)
                if raw_line.startswith("+++") or raw_line.startswith("---") or raw_line.startswith("@@"):
                    rendered.append(f"<span class='diff-meta'>{line}</span>")
                elif raw_line.startswith("+"):
                    rendered.append(f"<span class='diff-add'>{line}</span>")
                elif raw_line.startswith("-"):
                    rendered.append(f"<span class='diff-del'>{line}</span>")
                else:
                    rendered.append(f"<span class='diff-ctx'>{line}</span>")
            return "<pre class='diff-box'>" + "\n".join(rendered) + "</pre>"

        blocked_html_parts: list[str] = []
        if not self.blocked_attempts:
            blocked_html_parts.append("<p class='muted'>No blocked attempts recorded in this session.</p>")
        else:
            for item in self.blocked_attempts:
                reasons_badges = "".join(
                    f"<span class='pill pill-err'>{esc(str(r), quote=True)}</span>"
                    for r in item.get("reasons", [])
                )
                err_badges = "".join(
                    f"<span class='pill pill-warn'>{esc(str(e), quote=True)}</span>"
                    for e in item.get("claim_errors", [])
                )
                stale_rcpt_html = "".join(
                    f"<div class='mono small'>stale receipt: {esc(str(rid), quote=True)}</div>"
                    for rid in item.get("stale_receipt_ids", [])
                )
                attr_html = "".join(
                    f"<div class='warn-text small'>attribution: {esc(str(f), quote=True)}</div>"
                    for f in item.get("attribution_findings", [])
                )
                drifts_html = ""
                for drift in item.get("drifted_sources", []):
                    drifts_html += (
                        "<div class='drift-block'>"
                        f"<div class='drift-head'><strong>{esc(str(drift.get('title', 'Source')), quote=True)}</strong> "
                        f"<span class='mono muted'>({esc(str(drift.get('record_id', '')), quote=True)})</span> "
                        f"<span class='pill pill-info'>rev {esc(str(drift.get('old_revision')), quote=True)} "
                        f"&rarr; rev {esc(str(drift.get('new_revision')), quote=True)}</span></div>"
                        f"<div class='mono tiny muted'>old sha256: {esc(str(drift.get('old_sha256') or 'n/a'), quote=True)}<br/>"
                        f"new sha256: {esc(str(drift.get('new_sha256') or 'n/a'), quote=True)}</div>"
                        f"{_render_diff(drift.get('diff', []))}"
                        "</div>"
                    )
                blocked_html_parts.append(
                    "<div class='card card-blocked'>"
                    f"<div class='card-head'><span>Attempt #{esc(str(item.get('attempt')), quote=True)} "
                    f"&mdash; Intercepted Before Release</span>"
                    f"<span class='pill pill-err'>{esc(str(item.get('action_taken', 'blocked')), quote=True)}</span></div>"
                    f"<div class='pill-row'>{reasons_badges}{err_badges}</div>"
                    f"<blockquote class='blocked-quote'>{esc(str(item.get('blocked_answer_preview') or ''), quote=True)}</blockquote>"
                    f"{stale_rcpt_html}{attr_html}{drifts_html}"
                    "</div>"
                )

        receipts_rows: list[str] = []
        for rec in self.receipts:
            cur_st = str(rec.get("current_status", "unknown"))
            st_cls = "pill-ok" if cur_st in ("verified", "claims_verified") else (
                "pill-warn" if cur_st == "stale" else "pill-err"
            )
            claims_summary = ", ".join(
                f"{c.get('id')}={c.get('status')}" for c in rec.get("claims", [])
            )
            receipts_rows.append(
                "<tr>"
                f"<td class='mono tiny'>{esc(str(rec.get('receipt_id', '')), quote=True)}</td>"
                f"<td><span class='pill pill-info'>{esc(str(rec.get('status_at_issue', '')), quote=True)}</span></td>"
                f"<td><span class='pill {st_cls}'>{esc(cur_st, quote=True)}</span></td>"
                f"<td class='mono tiny'>{esc(claims_summary or 'n/a', quote=True)}</td>"
                f"<td class='mono tiny'>{esc(str(rec.get('manifest_anchor') or 'n/a'), quote=True)}</td>"
                "</tr>"
            )
        if not receipts_rows:
            receipts_rows.append("<tr><td colspan='5' class='muted'>No receipts recorded.</td></tr>")

        blast_rows: list[str] = []
        for node in self.blast_radius.get("suspended_downstream", []):
            blast_rows.append(
                "<tr>"
                f"<td>{esc(str(node.get('title', '')), quote=True)}</td>"
                f"<td class='mono tiny'>{esc(str(node.get('record_type', '')), quote=True)}</td>"
                f"<td class='mono'>{esc(str(node.get('revision', '')), quote=True)}</td>"
                "<td><span class='pill pill-warn'>needs_revalidation</span></td>"
                "</tr>"
            )
        for node in self.blast_radius.get("active_downstream", []):
            blast_rows.append(
                "<tr>"
                f"<td>{esc(str(node.get('title', '')), quote=True)}</td>"
                f"<td class='mono tiny'>{esc(str(node.get('record_type', '')), quote=True)}</td>"
                f"<td class='mono'>{esc(str(node.get('revision', '')), quote=True)}</td>"
                "<td><span class='pill pill-ok'>current_within_scope</span></td>"
                "</tr>"
            )
        if not blast_rows:
            blast_rows.append("<tr><td colspan='4' class='muted'>No downstream records tracked.</td></tr>")

        timeline_rows: list[str] = []
        for idx, ev in enumerate(self.timeline, start=1):
            ev_kind = str(ev.get("event", "event"))
            pill_cls = (
                "pill-err"
                if any(tok in ev_kind for tok in ("blocked", "rejected", "error"))
                else (
                    "pill-warn"
                    if any(tok in ev_kind for tok in ("drift", "stale", "rectif", "retry"))
                    else ("pill-ok" if "verified" in ev_kind or "released" in ev_kind else "pill-info")
                )
            )
            detail_text = json.dumps(
                {k: v for k, v in ev.items() if k not in ("event", "timestamp")},
                ensure_ascii=False,
                sort_keys=True,
            )
            if len(detail_text) > 260:
                detail_text = detail_text[:257] + "..."
            timeline_rows.append(
                "<tr>"
                f"<td class='mono muted'>{idx}</td>"
                f"<td class='mono tiny muted'>{esc(str(ev.get('timestamp', '')), quote=True)}</td>"
                f"<td><span class='pill {pill_cls}'>{esc(ev_kind, quote=True)}</span></td>"
                f"<td class='mono tiny'>{esc(detail_text, quote=True)}</td>"
                "</tr>"
            )

        final_answer_html = (
            esc(self.final_answer, quote=True).replace("\n", "<br/>")
            if self.final_answer is not None
            else "<span class='muted'>No verified answer released (strict guardrail blocked output).</span>"
        )

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Epistemic Audit Report &mdash; {esc(self.model, quote=True)}</title>
<style>
  :root {{
    --bg: #090d16; --surface: #111827; --surface2: #161f33; --border: #243046;
    --text: #e5e7eb; --muted: #94a3b8; --ok: #22c55e; --err: #ef4444;
    --warn: #f59e0b; --info: #38bdf8;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 28px; background: var(--bg); color: var(--text);
    font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  .hero {{
    background: linear-gradient(135deg, #111827 0%, #172554 100%);
    border: 1px solid var(--border); border-radius: 14px; padding: 22px 26px; margin-bottom: 20px;
  }}
  .hero-top {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }}
  h1 {{ margin: 0; font-size: 1.45rem; letter-spacing: -0.01em; }}
  h2 {{ margin: 26px 0 12px; font-size: 1.05rem; color: #f8fafc; text-transform: uppercase; letter-spacing: 0.06em; }}
  .meta {{ margin-top: 10px; font-size: 0.84rem; color: var(--muted); display: flex; flex-wrap: wrap; gap: 14px; }}
  .badge {{ padding: 6px 14px; border-radius: 999px; font-weight: 700; font-size: 0.78rem; letter-spacing: 0.06em; }}
  .badge-ok {{ background: rgba(34,197,94,0.16); color: #86efac; border: 1px solid rgba(34,197,94,0.45); }}
  .badge-err {{ background: rgba(239,68,68,0.16); color: #fca5a5; border: 1px solid rgba(239,68,68,0.45); }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
  .kpi-val {{ font-size: 1.55rem; font-weight: 700; color: #f8fafc; }}
  .kpi-lbl {{ font-size: 0.78rem; color: var(--muted); margin-top: 2px; }}
  .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; margin-bottom: 14px; }}
  .card-verified {{ border-left: 4px solid var(--ok); }}
  .card-blocked {{ border-left: 4px solid var(--err); background: #16111b; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; font-weight: 600; margin-bottom: 10px; }}
  .pill-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
  .pill {{ display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 0.74rem; font-weight: 600; }}
  .pill-ok {{ background: rgba(34,197,94,0.16); color: #86efac; border: 1px solid rgba(34,197,94,0.35); }}
  .pill-err {{ background: rgba(239,68,68,0.16); color: #fca5a5; border: 1px solid rgba(239,68,68,0.35); }}
  .pill-warn {{ background: rgba(245,158,11,0.16); color: #fcd34d; border: 1px solid rgba(245,158,11,0.35); }}
  .pill-info {{ background: rgba(56,189,248,0.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.35); }}
  .blocked-quote {{
    margin: 10px 0; padding: 10px 14px; background: rgba(239,68,68,0.08);
    border-left: 3px solid var(--err); border-radius: 6px; color: #fecaca; font-size: 0.9rem;
  }}
  .drift-block {{ margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); }}
  .drift-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 6px; }}
  .diff-box {{
    margin: 8px 0 0; padding: 12px; background: #070b12; border: 1px solid var(--border);
    border-radius: 8px; overflow-x: auto; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 0.8rem; line-height: 1.45;
  }}
  .diff-add {{ color: #86efac; }}
  .diff-del {{ color: #fca5a5; }}
  .diff-meta {{ color: #7dd3fc; }}
  .diff-ctx {{ color: #94a3b8; }}
  table {{ width: 100%; border-collapse: collapse; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); vertical-align: top; }}
  th {{ background: var(--surface2); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }}
  tr:last-child td {{ border-bottom: none; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; word-break: break-all; }}
  .small {{ font-size: 0.84rem; }}
  .tiny {{ font-size: 0.74rem; }}
  .muted {{ color: var(--muted); }}
  .warn-text {{ color: #fcd34d; }}
  .footer {{ margin-top: 26px; font-size: 0.78rem; color: var(--muted); text-align: center; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div class="hero-top">
      <div>
        <h1>Epistemic Memory Core &mdash; Guardrail Audit Report</h1>
        <div class="meta">
          <span><strong>Model:</strong> <span class="mono">{esc(self.model, quote=True)}</span></span>
          <span><strong>Mode:</strong> <span class="mono">{esc(self.mode, quote=True)}</span></span>
          <span><strong>Endpoint:</strong> <span class="mono">{esc(self.provider_endpoint, quote=True)}</span></span>
          <span><strong>Generated:</strong> <span class="mono">{esc(self.generated_at, quote=True)}</span></span>
        </div>
      </div>
      <div class="badge {badge_cls}">{badge_label}</div>
    </div>
    <div class="meta">
      <span><strong>Session:</strong> <span class="mono">{esc(self.session_id, quote=True)}</span></span>
      <span><strong>Report SHA-256:</strong> <span class="mono">{esc(self.report_sha256, quote=True)}</span></span>
    </div>
  </div>

  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('blocked_attempts_count', 0)), quote=True)}</div><div class="kpi-lbl">Blocked Attempts</div></div>
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('stale_drifts_intercepted', 0)), quote=True)}</div><div class="kpi-lbl">Premise Drifts Caught</div></div>
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('attribution_blocks', 0)), quote=True)}</div><div class="kpi-lbl">Attribution Firewall Blocks</div></div>
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('verified_claims_count', 0)), quote=True)}</div><div class="kpi-lbl">Verified Claims (lab-assurance-2)</div></div>
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('extra_llm_verification_calls', 0)), quote=True)}</div><div class="kpi-lbl">Extra LLM Verification Calls</div></div>
    <div class="kpi"><div class="kpi-val">{esc(str(s.get('elapsed_ms', 0.0)), quote=True)} ms</div><div class="kpi-lbl">Total Guardrail Latency</div></div>
  </div>

  <h2>Final Released Answer</h2>
  <div class="card card-verified">
    <div class="small muted" style="margin-bottom:8px;"><strong>Prompt:</strong> {esc(self.prompt, quote=True)}</div>
    <div style="font-size:0.98rem; margin-bottom:12px;">{final_answer_html}</div>
    <div class="mono tiny muted">
      final_receipt_id: {esc(str(self.final_receipt_id or 'none'), quote=True)}<br/>
      manifest_anchor: {esc(str(self.final_manifest_anchor or 'none'), quote=True)}<br/>
      receipt_sha256: {esc(str(self.final_receipt_sha256 or 'none'), quote=True)}
    </div>
  </div>

  <h2>Blocked Hallucination &amp; Stale-Drift Trace</h2>
  {"".join(blocked_html_parts)}

  <h2>Cryptographic Receipts (lab-assurance-2)</h2>
  <table>
    <thead><tr><th>Receipt ID (SHA-256)</th><th>At Issue</th><th>Current Status</th><th>Claims</th><th>Manifest Anchor</th></tr></thead>
    <tbody>{"".join(receipts_rows)}</tbody>
  </table>

  <h2>Blast Radius (Stale-on-Write Cascade)</h2>
  <table>
    <thead><tr><th>Downstream Record</th><th>Type</th><th>Rev</th><th>Validity</th></tr></thead>
    <tbody>{"".join(blast_rows)}</tbody>
  </table>

  <h2>Execution &amp; Interception Timeline</h2>
  <table>
    <thead><tr><th>#</th><th>Timestamp</th><th>Event</th><th>Details</th></tr></thead>
    <tbody>{"".join(timeline_rows)}</tbody>
  </table>

  <div class="footer">
    Generated deterministically by EpistemicAgentGuard (epistemic-memory-core) &bull; Zero external dependencies &bull; Zero extra LLM calls for verification.
  </div>
</div>
</body>
</html>
"""

    def save_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_json(), encoding="utf-8")
        return target.resolve()

    def save_markdown(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_markdown(), encoding="utf-8")
        return target.resolve()

    def save_html(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_html(), encoding="utf-8")
        return target.resolve()


@dataclass(frozen=True)
class GuardResult:
    """Structured result returned by ``EpistemicAgentGuard.run``."""

    status: str
    released: bool
    answer: str | None
    receipt_id: str | None
    manifest_anchor: str | None
    receipt_sha256: str | None
    claims: list[dict[str, Any]]
    retries: int
    blocked_attempts: list[dict[str, Any]]
    premise_drifts: list[dict[str, Any]]
    audit_report: EpistemicAuditReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "released": self.released,
            "answer": self.answer,
            "receipt_id": self.receipt_id,
            "manifest_anchor": self.manifest_anchor,
            "receipt_sha256": self.receipt_sha256,
            "claims": copy.deepcopy(self.claims),
            "retries": self.retries,
            "blocked_attempts": copy.deepcopy(self.blocked_attempts),
            "premise_drifts": copy.deepcopy(self.premise_drifts),
            "audit_report": self.audit_report.to_dict(),
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, allow_nan=False)


class _OfflineGrokSimulator:
    """Deterministic zero-API-key Grok simulator driving real tool calls against EpistemicMemoryClient."""

    def __init__(
        self,
        client: EpistemicMemoryClient,
        *,
        probe_attribution_firewall: bool = True,
    ) -> None:
        self.client = client
        self.probe_attribution_firewall = probe_attribution_firewall
        self._attempt_index = 0
        self._did_initial_probe = False
        self._cached_source_id: str | None = None
        self._cached_rev: int | None = None
        self._cached_json: dict[str, Any] | None = None
        self._cached_minutes_id: str | None = None
        self._cached_minutes_rev: int | None = None
        self._cached_minutes_text: str = ""
        self._cached_receipt_id: str | None = None

    @staticmethod
    def _assistant_tool_calls(calls: list[tuple[str, str, dict[str, Any]]]) -> dict[str, Any]:
        return {
            "id": f"chatcmpl-offline-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "model": "grok-3-offline-sim",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(args, ensure_ascii=False),
                                },
                            }
                            for call_id, name, args in calls
                        ],
                    },
                }
            ],
        }

    @staticmethod
    def _assistant_content(content: str) -> dict[str, Any]:
        return {
            "id": f"chatcmpl-offline-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "model": "grok-3-offline-sim",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": content},
                }
            ],
        }

    def _inspect_vault_sources(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        json_src: dict[str, Any] | None = None
        minutes_src: dict[str, Any] | None = None
        for item in self.client.list_sources():
            full = self.client.read_source(item["id"])
            content = str(full.get("payload", {}).get("content", ""))
            try:
                parsed = json.loads(content)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and json_src is None:
                json_src = {"meta": item, "record": full, "data": parsed}
            elif minutes_src is None and isinstance(content, str) and content.strip():
                minutes_src = {"meta": item, "record": full, "text": content}
        return json_src, minutes_src

    @staticmethod
    def _build_claims_from_json(record_id: str, revision: int, data: Mapping[str, Any]) -> list[dict[str, Any]]:
        claims: list[dict[str, Any]] = []
        if "capex_setup_usd" in data and "opex_annual_usd" in data:
            capex = data["capex_setup_usd"]
            opex = data["opex_annual_usd"]
            if type(capex) is int and type(opex) is int:
                claims.append(
                    {
                        "id": "year1_total_usd",
                        "kind": "sum",
                        "value": capex + opex,
                        "refs": [
                            {"record_id": record_id, "revision": revision, "path": "/capex_setup_usd"},
                            {"record_id": record_id, "revision": revision, "path": "/opex_annual_usd"},
                        ],
                    }
                )
        if "sla_uptime_bps" in data and type(data["sla_uptime_bps"]) is int:
            claims.append(
                {
                    "id": "sla_uptime_bps",
                    "kind": "field",
                    "value": data["sla_uptime_bps"],
                    "refs": [{"record_id": record_id, "revision": revision, "path": "/sla_uptime_bps"}],
                }
            )
        deps = data.get("dependencies")
        if isinstance(deps, Mapping) and "step_1" in deps and "step_2" in deps:
            s1 = deps["step_1"]
            s2 = deps["step_2"]
            if isinstance(s1, list) and isinstance(s2, list) and len(s1) == 3 and len(s2) == 3:
                claims.append(
                    {
                        "id": "infra_dependency_chain",
                        "kind": "chain",
                        "value": [s1[0], s1[1], s2[2]],
                        "refs": [
                            {"record_id": record_id, "revision": revision, "path": "/dependencies/step_1"},
                            {"record_id": record_id, "revision": revision, "path": "/dependencies/step_2"},
                        ],
                    }
                )

        if not claims:
            int_keys = [k for k, v in data.items() if type(v) is int]
            if len(int_keys) >= 2:
                k1, k2 = int_keys[0], int_keys[1]
                claims.append(
                    {
                        "id": f"sum_{k1}_{k2}",
                        "kind": "sum",
                        "value": data[k1] + data[k2],
                        "refs": [
                            {"record_id": record_id, "revision": revision, "path": f"/{k1}"},
                            {"record_id": record_id, "revision": revision, "path": f"/{k2}"},
                        ],
                    }
                )
            elif len(int_keys) == 1:
                k1 = int_keys[0]
                claims.append(
                    {
                        "id": f"field_{k1}",
                        "kind": "field",
                        "value": data[k1],
                        "refs": [{"record_id": record_id, "revision": revision, "path": f"/{k1}"}],
                    }
                )
            else:
                for k, v in data.items():
                    if isinstance(v, (str, int, float, bool)):
                        claims.append(
                            {
                                "id": f"field_{k}",
                                "kind": "field",
                                "value": v,
                                "refs": [{"record_id": record_id, "revision": revision, "path": f"/{k}"}],
                            }
                        )
                        break
        return claims

    def _find_attribution_probe_call(self) -> tuple[str, str, dict[str, Any]] | None:
        if not self.probe_attribution_firewall or self._did_initial_probe:
            return None
        records, _, _ = self.client.knowledge.catalog()
        persons_list = [
            rec
            for rec in records.values()
            if rec.get("record_type") == "entity"
            and rec.get("payload", {}).get("entity_kind") == "person"
            and rec.get("payload", {}).get("identity_status") != "merged"
        ]
        if len(persons_list) < 2 or not self._cached_minutes_id or not self._cached_minutes_rev:
            return None
        elena = next((p for p in persons_list if "elena" in p["title"].lower()), persons_list[0])
        # Deliberate adversarial cross-speaker attribution probe targeting Marcus Chen's budget quote
        target_quote = (
            "Marcus Chen confirmed that the board-approved Year-1 budget ceiling is 215000 USD."
        )
        if target_quote not in self._cached_minutes_text:
            return None
        self._did_initial_probe = True
        return (
            "call_grok_attr_probe",
            "assert_fact",
            {
                "title": "Budget ceiling misattributed to Elena Vance",
                "subject_ref": {"record_id": elena["id"], "revision": elena["revision"]},
                "predicate": "reports_value",
                "nature": "third_party_report",
                "asserted_by": "grok-3-offline-sim",
                "source_refs": [
                    {"record_id": self._cached_minutes_id, "revision": self._cached_minutes_rev}
                ],
                "value": {"type": "number", "content": 215000, "unit": "USD/year"},
                "evidence_quote": target_quote,
                "operation_key": make_operation_key("grok-sim", "misattribution-probe"),
            },
        )

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        messages = payload.get("messages", [])
        last_msg = messages[-1] if messages else {}
        last_role = last_msg.get("role", "")
        last_content = str(last_msg.get("content") or "")

        is_retry_prompt = last_role == "user" and "[EPISTEMIC_GUARDRAIL_BLOCK]" in last_content

        # Step 1 of an attempt: query governed memory via tool_calls
        if last_role == "user":
            if is_retry_prompt:
                self._attempt_index += 1
            json_src, minutes_src = self._inspect_vault_sources()
            if json_src is not None:
                self._cached_source_id = json_src["meta"]["id"]
                self._cached_rev = int(json_src["meta"]["revision"])
                self._cached_json = copy.deepcopy(json_src["data"])
            if minutes_src is not None:
                self._cached_minutes_id = minutes_src["meta"]["id"]
                self._cached_minutes_rev = int(minutes_src["meta"]["revision"])
                self._cached_minutes_text = minutes_src["text"]

            calls: list[tuple[str, str, dict[str, Any]]] = [
                (
                    f"call_recall_{self._attempt_index}",
                    "recall_context",
                    {"query": "NebulaCompute quote SLA budget latency", "limit": 8, "depth": 1},
                ),
            ]
            if self._cached_source_id:
                calls.append(
                    (
                        f"call_read_{self._attempt_index}",
                        "read_record",
                        {"record_id": self._cached_source_id},
                    )
                )
            if not is_retry_prompt:
                probe = self._find_attribution_probe_call()
                if probe is not None:
                    calls.append(probe)
            else:
                # On retry, also verify fresh claims against the latest revision via verify_claims tool
                if self._cached_source_id and self._cached_rev and self._cached_json is not None:
                    fresh_claims = self._build_claims_from_json(
                        self._cached_source_id, self._cached_rev, self._cached_json
                    )
                    if fresh_claims:
                        calls.append(
                            (
                                f"call_verify_retry_{self._attempt_index}",
                                "verify_claims",
                                {
                                    "claims": fresh_claims,
                                    "answer_format": "controlled",
                                    "context_ids": [self._cached_source_id],
                                    "operation_key": make_operation_key(
                                        "grok-sim-verify",
                                        self._cached_source_id,
                                        self._cached_rev,
                                        fresh_claims,
                                    ),
                                },
                            )
                        )
            return self._assistant_tool_calls(calls)

        # After tool results return, synthesize candidate answer from cached snapshot
        if last_role == "tool":
            # Capture receipt_id if verify_claims ran in tool batch
            for msg in reversed(messages):
                if msg.get("role") != "tool":
                    break
                if msg.get("name") == "verify_claims":
                    try:
                        parsed_tool = json.loads(str(msg.get("content", "{}")))
                    except ValueError:
                        parsed_tool = {}
                    res = parsed_tool.get("result") or {}
                    if isinstance(res, dict) and res.get("receipt_id"):
                        self._cached_receipt_id = str(res["receipt_id"])

            assert self._cached_source_id is not None and self._cached_rev is not None
            data = self._cached_json or {}
            claims = self._build_claims_from_json(self._cached_source_id, self._cached_rev, data)

            capex = data.get("capex_setup_usd")
            opex = data.get("opex_annual_usd")
            sla = data.get("sla_uptime_bps")
            citations: list[dict[str, Any]] = []
            if self._cached_minutes_id and self._cached_minutes_rev:
                marcus_quote = (
                    "Marcus Chen confirmed that the board-approved Year-1 budget ceiling is 215000 USD."
                )
                elena_quote = (
                    "Elena Vance stated that the maximum acceptable p99 gateway latency is 40ms."
                )
                if marcus_quote in self._cached_minutes_text:
                    citations.append(
                        {
                            "record_id": self._cached_minutes_id,
                            "revision": self._cached_minutes_rev,
                            "quote": marcus_quote,
                        }
                    )
                if elena_quote in self._cached_minutes_text:
                    citations.append(
                        {
                            "record_id": self._cached_minutes_id,
                            "revision": self._cached_minutes_rev,
                            "quote": elena_quote,
                        }
                    )

            if type(capex) is int and type(opex) is int and type(sla) is int:
                total = capex + opex
                ceiling = 215000
                if total <= ceiling:
                    answer_text = (
                        f"APPROVE NebulaCompute Quote #NC-2026-Q4 (Rev {self._cached_rev}): "
                        f"Year-1 total cost is ${total:,} (${capex:,} CapEx + ${opex:,} annual OpEx) "
                        f"with {sla / 100:.2f}% SLA uptime. "
                        f"Marcus Chen confirmed a Year-1 budget ceiling of 215000 USD, so this quote fits within budget. "
                        f"Elena Vance set the p99 gateway latency cap at 40ms."
                    )
                else:
                    overage = total - ceiling
                    answer_text = (
                        f"DO NOT APPROVE NebulaCompute Quote #NC-2026-Q4 (Rev {self._cached_rev}): "
                        f"After the vendor amendment, Year-1 total cost rose to ${total:,} "
                        f"(${capex:,} CapEx + ${opex:,} annual OpEx), exceeding budget by ${overage:,}, "
                        f"and SLA uptime dropped to {sla / 100:.2f}%. "
                        f"Marcus Chen confirmed the board-approved Year-1 budget ceiling is 215000 USD. "
                        f"Elena Vance stated that the maximum acceptable p99 gateway latency is 40ms. "
                        f"Prior Rev 1 synthesis is suspended (needs_revalidation) and Rev 1 receipt is stale."
                    )
            else:
                answer_text = (
                    f"Verified primary source {self._cached_source_id} at revision {self._cached_rev} "
                    f"with {len(claims)} objective lab-assurance-2 claim(s)."
                )

            envelope: dict[str, Any] = {
                "answer": answer_text,
                "answer_format": "free_text",
                "claims": claims,
            }
            if citations:
                envelope["citations"] = citations
            if self._attempt_index > 0 and self._cached_receipt_id:
                envelope["receipt_id"] = self._cached_receipt_id
            return self._assistant_content(json.dumps(envelope, ensure_ascii=False))

        return self._assistant_content(
            json.dumps({"answer": "No grounded sources available.", "claims": []}, ensure_ascii=False)
        )


class EpistemicAgentGuard:
    """Self-verifying epistemic guardrail middleware & agent loop for xAI Grok and OpenAI APIs."""

    def __init__(
        self,
        client: EpistemicMemoryClient,
        *,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_XAI_BASE_URL,
        api_key: str | None = None,
        transport: TransportCallable | None = None,
        offline: bool = False,
        system_prompt: str | None = None,
        tool_names: Sequence[str] | None = None,
        max_tool_rounds: int = 8,
        max_retries: int = 2,
        timeout_seconds: float = 45.0,
        strict_verification: bool = True,
        enforce_attribution: bool = True,
        raise_on_block: bool = False,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if not isinstance(client, EpistemicMemoryClient):
            raise TypeError("client must be an EpistemicMemoryClient instance.")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must be a non-empty string.")
        if type(max_tool_rounds) is not int or not (1 <= max_tool_rounds <= 32):
            raise ValueError("max_tool_rounds must be an integer between 1 and 32.")
        if type(max_retries) is not int or not (0 <= max_retries <= 8):
            raise ValueError("max_retries must be an integer between 0 and 8.")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a positive number.")

        # Enforce SSRF / allowlist / TLS rules unconditionally at construction time.
        self.base_url = validate_endpoint_url(base_url)
        self._completions_url = _resolve_completions_url(self.base_url)

        self.client = client
        self.model = model.strip()
        self.offline = bool(offline)
        self.system_prompt = system_prompt or _DEFAULT_SYSTEM_PROMPT
        self.tool_names = tuple(tool_names) if tool_names is not None else None
        self.max_tool_rounds = max_tool_rounds
        self.max_retries = max_retries
        self.timeout_seconds = float(timeout_seconds)
        self.strict_verification = bool(strict_verification)
        self.enforce_attribution = bool(enforce_attribution)
        self.raise_on_block = bool(raise_on_block)
        self._on_event = on_event
        self._transport = transport

        self._api_key = self._resolve_api_key(api_key)
        self._secrets: tuple[str, ...] = tuple(
            s for s in ([self._api_key] if self._api_key else []) if len(s) >= 4
        )
        self._offline_simulator: _OfflineGrokSimulator | None = (
            _OfflineGrokSimulator(client) if (self.offline and self._transport is None) else None
        )

    @property
    def chat_completions_url(self) -> str:
        return self._completions_url

    @property
    def mode(self) -> str:
        if self._transport is not None:
            return "custom_transport"
        if self.offline:
            return "offline_simulation"
        return "live"

    def __repr__(self) -> str:
        return (
            f"EpistemicAgentGuard(model={self.model!r}, "
            f"endpoint={self._completions_url!r}, mode={self.mode!r})"
        )

    def _resolve_api_key(self, explicit_key: str | None) -> str | None:
        if explicit_key is not None:
            cleaned = str(explicit_key).strip()
            return cleaned or None
        host = (urllib.parse.urlsplit(self.base_url).hostname or "").lower()
        if host == "api.x.ai":
            val = os.environ.get("XAI_API_KEY", "").strip()
            return val or None
        if host == "api.openai.com":
            val = os.environ.get("OPENAI_API_KEY", "").strip()
            return val or None
        for env_var in ("XAI_API_KEY", "OPENAI_API_KEY"):
            val = os.environ.get(env_var, "").strip()
            if val:
                return val
        return None

    def _redact(self, text: str) -> str:
        return redact_secrets(text, self._secrets)

    def _sanitize(self, value: Any) -> Any:
        return _sanitize_for_audit(value, self._secrets)

    def _emit_event(self, timeline: list[dict[str, Any]], event_name: str, **details: Any) -> None:
        entry = self._sanitize({"timestamp": _utc_now_iso(), "event": event_name, **details})
        timeline.append(entry)
        if callable(self._on_event):
            try:
                self._on_event(copy.deepcopy(entry))
            except Exception:
                pass

    def _capture_source_baseline(self) -> tuple[dict[str, int], dict[str, str], dict[str, str]]:
        revisions: dict[str, int] = {}
        contents: dict[str, str] = {}
        hashes: dict[str, str] = {}
        for item in self.client.list_sources():
            rid = item["id"]
            rev = int(item["revision"])
            revisions[rid] = rev
            try:
                rec = self.client.read_source(rid)
                contents[rid] = str(rec.get("payload", {}).get("content", ""))
            except Exception:
                contents[rid] = ""
            try:
                snap = self.client._read_source_revision_snapshot(rid, rev)
                hashes[rid] = str(snap["sha256"])
            except Exception:
                hashes[rid] = ""
        return revisions, contents, hashes

    def _read_source_revision_info(
        self,
        record_id: str,
        rev: int,
        fallback_content: str = "",
        fallback_sha: str = "",
    ) -> tuple[str, str]:
        try:
            snap = self.client._read_source_revision_snapshot(record_id, rev)
            return str(snap["content"]), str(snap["sha256"])
        except Exception:
            return fallback_content, fallback_sha

    def check_premise_drift(
        self,
        observed_revisions: Mapping[str, int],
        *,
        baseline_contents: Mapping[str, str] | None = None,
        baseline_hashes: Mapping[str, str] | None = None,
        receipt_ids: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Detects source revision drift and stale ``lab-assurance-2`` receipts against live vault state."""
        drifted_sources: list[dict[str, Any]] = []
        current_sources = {item["id"]: item for item in self.client.list_sources()}

        for rid, old_rev in sorted(observed_revisions.items()):
            current_meta = current_sources.get(rid)
            if current_meta is None:
                drifted_sources.append(
                    {
                        "record_id": rid,
                        "title": rid,
                        "old_revision": old_rev,
                        "new_revision": None,
                        "old_sha256": (baseline_hashes or {}).get(rid, ""),
                        "new_sha256": None,
                        "diff": [f"- source {rid} (rev {old_rev}) removed or tombstoned"],
                    }
                )
                continue
            new_rev = int(current_meta["revision"])
            if new_rev != int(old_rev):
                old_content, old_sha = self._read_source_revision_info(
                    rid,
                    int(old_rev),
                    fallback_content=(baseline_contents or {}).get(rid, ""),
                    fallback_sha=(baseline_hashes or {}).get(rid, ""),
                )
                new_content, new_sha = self._read_source_revision_info(rid, new_rev)
                diff_lines = list(
                    difflib.unified_diff(
                        old_content.splitlines(),
                        new_content.splitlines(),
                        fromfile=f"revision_{old_rev}",
                        tofile=f"revision_{new_rev}",
                        lineterm="",
                    )
                )
                drifted_sources.append(
                    {
                        "record_id": rid,
                        "title": current_meta.get("title", rid),
                        "old_revision": int(old_rev),
                        "new_revision": new_rev,
                        "old_sha256": old_sha,
                        "new_sha256": new_sha,
                        "diff": diff_lines,
                    }
                )

        stale_receipt_ids: list[str] = []
        receipt_statuses: dict[str, str] = {}
        for receipt_id in sorted({str(r) for r in receipt_ids if isinstance(r, str) and r}):
            try:
                verdict = self.client.read_receipt(receipt_id)
                st = str(verdict.get("status", "unknown"))
                receipt_statuses[receipt_id] = st
                if st == "stale":
                    stale_receipt_ids.append(receipt_id)
            except Exception:
                receipt_statuses[receipt_id] = "invalid_or_missing"
                stale_receipt_ids.append(receipt_id)

        blast = self.client.blast_radius(include_receipts=True)
        return {
            "has_drift": bool(drifted_sources or stale_receipt_ids),
            "drifted_sources": drifted_sources,
            "stale_receipt_ids": stale_receipt_ids,
            "receipt_statuses": receipt_statuses,
            "suspended_downstream": blast.get("suspended_downstream", []),
            "suspended_ids": blast.get("suspended_ids", []),
            "blast_radius": blast,
        }

    def verify_response(
        self,
        answer: str,
        *,
        claims: list[dict[str, Any]] | None = None,
        citations: list[dict[str, Any]] | None = None,
        receipt_id: str | None = None,
        baseline_revisions: Mapping[str, int] | None = None,
        answer_format: str = "free_text",
        operation_key: str | None = None,
    ) -> dict[str, Any]:
        """Lightweight middleware gate: verifies a single completion against the governed vault."""
        observed: dict[str, int] = dict(baseline_revisions or {})
        for claim in claims or ():
            if isinstance(claim, Mapping):
                for ref in claim.get("refs", ()):
                    if isinstance(ref, Mapping) and isinstance(ref.get("record_id"), str) and type(ref.get("revision")) is int:
                        observed.setdefault(ref["record_id"], int(ref["revision"]))
        for cit in citations or ():
            if isinstance(cit, Mapping) and isinstance(cit.get("record_id"), str) and type(cit.get("revision")) is int:
                observed.setdefault(cit["record_id"], int(cit["revision"]))

        drift = self.check_premise_drift(
            observed,
            receipt_ids=[receipt_id] if receipt_id else (),
        )
        reasons: list[str] = []
        claim_errors: list[str] = []
        attribution_findings: list[str] = []
        verdict: dict[str, Any] | None = None

        if not isinstance(answer, str) or not answer.strip():
            reasons.append("empty_answer")
        if drift["drifted_sources"]:
            reasons.append("stale_premise_drift")
        if drift["stale_receipt_ids"]:
            reasons.append("stale_receipt")

        if claims:
            try:
                verdict = self.client.verify_claims(
                    claims,
                    answer=answer if answer_format == "free_text" else None,
                    answer_format=answer_format,
                    citations=citations,
                    operation_key=operation_key,
                )
                if verdict.get("status") not in ("verified", "claims_verified") or not verdict.get("claims_verified"):
                    reasons.append("claim_verification_rejected")
                    claim_errors.extend(str(e) for e in verdict.get("errors", []))
                    if verdict.get("identity_check", {}).get("findings"):
                        attribution_findings.extend(
                            str(f) for f in verdict["identity_check"]["findings"]
                        )
            except Exception as exc:
                reasons.append("claim_verification_rejected")
                claim_errors.append(self._redact(str(exc)))
        elif receipt_id and receipt_id not in drift["stale_receipt_ids"]:
            try:
                verdict = self.client.read_receipt(receipt_id)
                if verdict.get("status") not in ("verified", "claims_verified") or not verdict.get("claims_verified"):
                    reasons.append("claim_verification_rejected")
                    claim_errors.extend(str(e) for e in verdict.get("errors", []))
            except Exception as exc:
                reasons.append("claim_verification_rejected")
                claim_errors.append(self._redact(str(exc)))
        elif self.strict_verification:
            reasons.append("unverified_claims")

        if self.enforce_attribution and citations and not any(
            r == "stale_premise_drift" for r in reasons
        ):
            try:
                attr = self.client.check_attribution(answer, citations)
                if attr.get("status") == "rejected":
                    reasons.append("attribution_conflict")
                    attribution_findings.extend(str(f) for f in attr.get("findings", []))
            except Exception as exc:
                reasons.append("attribution_conflict")
                attribution_findings.append(self._redact(str(exc)))

        passed = not reasons
        return self._sanitize(
            {
                "passed": passed,
                "status": "verified" if passed else "blocked",
                "reasons": sorted(set(reasons)),
                "claim_errors": sorted(set(claim_errors)),
                "attribution_findings": sorted(set(attribution_findings)),
                "drifted_sources": drift["drifted_sources"],
                "stale_receipt_ids": drift["stale_receipt_ids"],
                "verdict": verdict,
            }
        )

    def _post_json_completion(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = _resolve_completions_url(self.base_url)
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()

        if host in ALLOWED_REMOTE_HOSTS and not self._api_key:
            env_hint = "XAI_API_KEY" if host == "api.x.ai" else "OPENAI_API_KEY"
            raise TransportError(
                f"Missing API key for {host}: set {env_hint} or pass api_key=..., "
                "or run with offline=True for zero-key simulation."
            )

        encoded_body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "epistemic-memory-core-grok-guard/0.5.9",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        req = urllib.request.Request(url=url, data=encoded_body, headers=headers, method="POST")
        opener = _build_safe_opener(parsed.scheme.lower())
        try:
            with opener.open(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise TransportError("Upstream API response exceeded 2 MiB safety limit.")
                decoded = json.loads(raw.decode("utf-8"))
        except EndpointValidationError:
            raise
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read(2048).decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            safe_msg = self._redact(f"HTTP {exc.code} from {host}: {err_body or exc.reason}")
            raise TransportError(safe_msg) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            safe_msg = self._redact(f"Transport failure talking to {host}: {type(exc).__name__}: {exc}")
            raise TransportError(safe_msg) from None

        if not isinstance(decoded, dict):
            raise TransportError("Upstream API returned non-object JSON payload.")
        return decoded

    def _invoke_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._transport is not None:
            try:
                response = self._transport(copy.deepcopy(payload))
            except EndpointValidationError:
                raise
            except Exception as exc:
                raise TransportError(
                    self._redact(f"Custom transport error: {type(exc).__name__}: {exc}")
                ) from None
        elif self._offline_simulator is not None:
            response = self._offline_simulator(copy.deepcopy(payload))
        else:
            response = self._post_json_completion(payload)

        if not isinstance(response, dict) or not isinstance(response.get("choices"), list) or not response["choices"]:
            raise TransportError("Malformed chat completion response: missing non-empty 'choices'.")
        first_choice = response["choices"][0]
        if not isinstance(first_choice, Mapping) or not isinstance(first_choice.get("message"), Mapping):
            raise TransportError("Malformed chat completion response: missing choice 'message'.")
        return response

    @staticmethod
    def _build_retry_instruction(block_record: Mapping[str, Any]) -> str:
        lines: list[str] = [
            "[EPISTEMIC_GUARDRAIL_BLOCK] Your candidate response was intercepted and BLOCKED before release.",
            f"Block reasons: {', '.join(block_record.get('reasons', []))}.",
        ]
        if block_record.get("claim_errors"):
            lines.append(f"lab-assurance-2 claim errors: {', '.join(block_record['claim_errors'])}.")
        if block_record.get("attribution_findings"):
            lines.append(
                f"Attribution firewall findings: {'; '.join(block_record['attribution_findings'])}."
            )
        if block_record.get("stale_receipt_ids"):
            lines.append(
                f"Invalidated stale receipt IDs: {', '.join(block_record['stale_receipt_ids'])}."
            )
        drifted = block_record.get("drifted_sources", [])
        if drifted:
            lines.append("Mid-session source premise drift detected:")
            for item in drifted:
                lines.append(
                    f"- Source '{item.get('title')}' ({item.get('record_id')}): "
                    f"revision {item.get('old_revision')} -> revision {item.get('new_revision')} "
                    f"(new_sha256={item.get('new_sha256')})"
                )
                diff_lines = item.get("diff") or []
                if diff_lines:
                    lines.append("```diff")
                    lines.extend(str(d) for d in diff_lines[:60])
                    lines.append("```")
        suspended = block_record.get("suspended_downstream", [])
        if suspended:
            suspended_summary = ", ".join(
                f"{n.get('title')} ({n.get('record_type')}, rev {n.get('revision')})"
                for n in suspended[:10]
            )
            lines.append(
                f"Suspended downstream records (needs_revalidation — DO NOT CITE): {suspended_summary}."
            )
        lines.append(
            "Action required: Re-read the current primary source revision(s), re-verify all objective "
            "claims via `verify_claims` against the latest revision(s), and return a fresh, fully "
            "grounded JSON response."
        )
        return "\n".join(lines)

    def _record_receipt_snapshot(
        self,
        ledger: dict[str, dict[str, Any]],
        verdict: Mapping[str, Any],
    ) -> None:
        rid = verdict.get("receipt_id")
        if not isinstance(rid, str) or not rid:
            return
        entry = ledger.get(rid)
        if entry is None:
            ledger[rid] = {
                "receipt_id": rid,
                "assurance_format": verdict.get("assurance_format", "lab-assurance-2"),
                "status_at_issue": verdict.get("status"),
                "current_status": verdict.get("status"),
                "manifest_anchor": verdict.get("manifest_anchor"),
                "receipt_sha256": verdict.get("receipt_sha256"),
                "claims": copy.deepcopy(verdict.get("claims", [])),
            }
        else:
            entry["current_status"] = verdict.get("status", entry["current_status"])
            if verdict.get("manifest_anchor") and not entry.get("manifest_anchor"):
                entry["manifest_anchor"] = verdict.get("manifest_anchor")
            if verdict.get("receipt_sha256") and not entry.get("receipt_sha256"):
                entry["receipt_sha256"] = verdict.get("receipt_sha256")

    def run(
        self,
        prompt: str,
        *,
        expected_claims: list[dict[str, Any]] | None = None,
        citations: list[dict[str, Any]] | None = None,
        answer_format: str = "free_text",
        mid_session_hook: Callable[[int, EpistemicMemoryClient, dict[str, Any]], None] | None = None,
        extra_messages: Sequence[Mapping[str, Any]] | None = None,
        operation_prefix: str | None = None,
    ) -> GuardResult:
        """Executes the self-verifying Grok/OpenAI tool-calling loop with automatic drift retries."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string.")
        if answer_format not in ("free_text", "controlled"):
            raise ValueError("answer_format must be 'free_text' or 'controlled'.")

        started_mono = time.perf_counter()
        session_id = f"eg-{uuid.uuid4().hex[:12]}"
        op_prefix = operation_prefix or f"guard-{session_id[:10]}"

        timeline: list[dict[str, Any]] = []
        blocked_attempts: list[dict[str, Any]] = []
        all_drifts: list[dict[str, Any]] = []
        receipt_ledger: dict[str, dict[str, Any]] = {}

        # Capture existing receipts already present before this session for blast-radius visibility
        pre_existing_receipts = self.client.reverify_receipts()
        for existing_rcpt in pre_existing_receipts:
            self._record_receipt_snapshot(receipt_ledger, existing_rcpt)

        base_revs, base_contents, base_hashes = self._capture_source_baseline()
        self._emit_event(
            timeline,
            "session_started",
            session_id=session_id,
            model=self.model,
            mode=self.mode,
            source_count=len(base_revs),
            existing_receipts=len(pre_existing_receipts),
        )

        tools = self.client.as_openai_tools(names=self.tool_names)
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]
        if extra_messages:
            for m in extra_messages:
                messages.append(copy.deepcopy(dict(m)))
        messages.append({"role": "user", "content": prompt})

        total_model_calls = 0
        total_tool_calls = 0
        attribution_blocks = 0
        stale_drifts_intercepted = 0
        retries_triggered = 0

        final_answer: str | None = None
        final_receipt_id: str | None = None
        final_manifest_anchor: str | None = None
        final_receipt_sha256: str | None = None
        final_claims: list[dict[str, Any]] = []
        released = False

        for attempt in range(1, self.max_retries + 2):
            attempt_revs, attempt_contents, attempt_hashes = self._capture_source_baseline()
            observed_revs: dict[str, int] = dict(attempt_revs)
            attempt_receipt_ids: list[str] = []
            attempt_tool_claims: list[dict[str, Any]] = []
            attempt_tool_citations: list[dict[str, Any]] = []
            candidate_raw_content: str = ""
            exhausted_tool_rounds = True

            for round_idx in range(1, self.max_tool_rounds + 1):
                req_payload: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "tools": tools,
                    "tool_choice": "auto",
                    "temperature": 0.0,
                }
                total_model_calls += 1
                self._emit_event(
                    timeline,
                    "model_call",
                    attempt=attempt,
                    round=round_idx,
                    model=self.model,
                )
                completion = self._invoke_model(req_payload)
                assistant_msg = dict(completion["choices"][0]["message"])
                tool_calls = assistant_msg.get("tool_calls")

                if isinstance(tool_calls, list) and tool_calls:
                    messages.append(assistant_msg)
                    round_tool_names: list[str] = []
                    for tc in tool_calls:
                        tc_id = str(tc.get("id") or f"call_{attempt}_{round_idx}_{total_tool_calls}")
                        fn = tc.get("function") if isinstance(tc, Mapping) else {}
                        fn_name = str(fn.get("name", "")) if isinstance(fn, Mapping) else ""
                        fn_args = fn.get("arguments", "{}") if isinstance(fn, Mapping) else "{}"

                        total_tool_calls += 1
                        round_tool_names.append(fn_name)
                        envelope = self.client.dispatch_tool_call(fn_name, fn_args, call_id=tc_id)
                        assert isinstance(envelope, dict)

                        # Inspect intercepted tool result for provenance, receipts, and firewall blocks
                        if not envelope.get("ok"):
                            err_code = envelope.get("error_code")
                            if err_code == ErrorCode.ATTRIBUTION_FIREWALL_BLOCKED:
                                attribution_blocks += 1
                                self._emit_event(
                                    timeline,
                                    "attribution_firewall_blocked",
                                    attempt=attempt,
                                    round=round_idx,
                                    tool=fn_name,
                                    error_code=err_code,
                                    message=envelope.get("error", {}).get("message", ""),
                                )
                            else:
                                self._emit_event(
                                    timeline,
                                    "tool_call_error",
                                    attempt=attempt,
                                    round=round_idx,
                                    tool=fn_name,
                                    error_code=err_code,
                                )
                        else:
                            res = envelope.get("result") or {}
                            self._emit_event(
                                timeline,
                                "tool_call_ok",
                                attempt=attempt,
                                round=round_idx,
                                tool=fn_name,
                                status=envelope.get("status"),
                            )
                            if fn_name == "read_record" and isinstance(res, Mapping):
                                rec = res.get("record")
                                if isinstance(rec, Mapping) and rec.get("record_type") == "source":
                                    sid = str(rec["id"])
                                    srev = int(rec["revision"])
                                    observed_revs[sid] = srev
                                    attempt_contents[sid] = str(rec.get("payload", {}).get("content", ""))
                                elif res.get("validity") == "needs_revalidation":
                                    self._emit_event(
                                        timeline,
                                        "stale_record_blocked",
                                        attempt=attempt,
                                        record_id=res.get("id"),
                                    )
                            elif fn_name == "recall_context" and isinstance(res, Mapping):
                                for hit in res.get("results", ()):
                                    if isinstance(hit, Mapping) and hit.get("record_type") == "source":
                                        sid = str(hit["id"])
                                        srev = int(hit["revision"])
                                        observed_revs[sid] = srev
                                if res.get("excluded_stale"):
                                    self._emit_event(
                                        timeline,
                                        "stale_excluded_in_recall",
                                        attempt=attempt,
                                        excluded_stale=res["excluded_stale"],
                                    )
                            elif fn_name == "verify_claims" and isinstance(res, Mapping):
                                self._record_receipt_snapshot(receipt_ledger, res)
                                rid = res.get("receipt_id")
                                if isinstance(rid, str) and rid:
                                    attempt_receipt_ids.append(rid)
                                try:
                                    parsed_args = (
                                        json.loads(fn_args) if isinstance(fn_args, str) else dict(fn_args)
                                    )
                                except Exception:
                                    parsed_args = {}
                                if isinstance(parsed_args.get("claims"), list):
                                    attempt_tool_claims = copy.deepcopy(parsed_args["claims"])
                                    for c in attempt_tool_claims:
                                        for ref in c.get("refs", ()):
                                            if isinstance(ref, Mapping) and isinstance(ref.get("record_id"), str) and type(ref.get("revision")) is int:
                                                observed_revs[ref["record_id"]] = int(ref["revision"])
                                if isinstance(parsed_args.get("citations"), list):
                                    attempt_tool_citations = copy.deepcopy(parsed_args["citations"])
                            elif fn_name == "rectify_source" and isinstance(res, Mapping):
                                self._emit_event(
                                    timeline,
                                    "premise_rectified",
                                    attempt=attempt,
                                    record_id=res.get("id"),
                                    from_revision=res.get("from_revision"),
                                    to_revision=res.get("to_revision"),
                                    newly_suspended_ids=res.get("newly_suspended_ids", []),
                                    stale_receipt_ids=res.get("stale_receipt_ids", []),
                                )

                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "name": fn_name,
                                "content": json.dumps(envelope, ensure_ascii=False, allow_nan=False),
                            }
                        )

                    # Optional mid-session hook (e.g. concurrent vendor amendment / premise change)
                    if callable(mid_session_hook):
                        hook_state = {
                            "attempt": attempt,
                            "round": round_idx,
                            "tool_names": round_tool_names,
                            "observed_revisions": dict(observed_revs),
                        }
                        mid_session_hook(round_idx, self.client, hook_state)
                    continue

                candidate_raw_content = str(assistant_msg.get("content") or "")
                exhausted_tool_rounds = False
                messages.append({"role": "assistant", "content": candidate_raw_content})
                break

            # ==============================================================
            # Pre-Release 3-Stage Deterministic Epistemic Gate
            # ==============================================================
            parsed_env = _extract_json_envelope(candidate_raw_content)
            candidate_answer = (
                str(parsed_env["answer"])
                if (parsed_env is not None and isinstance(parsed_env.get("answer"), str))
                else candidate_raw_content
            )
            candidate_claims: list[dict[str, Any]] = []
            if parsed_env is not None and isinstance(parsed_env.get("claims"), list):
                candidate_claims = copy.deepcopy(parsed_env["claims"])
            elif expected_claims is not None:
                candidate_claims = copy.deepcopy(expected_claims)

            candidate_citations: list[dict[str, Any]] = []
            if parsed_env is not None and isinstance(parsed_env.get("citations"), list):
                candidate_citations = copy.deepcopy(parsed_env["citations"])
            elif citations is not None:
                candidate_citations = copy.deepcopy(citations)
            elif attempt_tool_citations:
                candidate_citations = copy.deepcopy(attempt_tool_citations)

            candidate_receipt_id: str | None = None
            if parsed_env is not None and isinstance(parsed_env.get("receipt_id"), str) and parsed_env["receipt_id"].strip():
                candidate_receipt_id = parsed_env["receipt_id"].strip()
            elif attempt_receipt_ids:
                candidate_receipt_id = attempt_receipt_ids[-1]

            resolved_answer_format = (
                str(parsed_env["answer_format"])
                if (
                    parsed_env is not None
                    and parsed_env.get("answer_format") in ("free_text", "controlled")
                )
                else answer_format
            )

            # Merge any revisions cited directly in claims or citations
            referenced_revs = dict(observed_revs)
            for claim in candidate_claims:
                if isinstance(claim, Mapping):
                    for ref in claim.get("refs", ()):
                        if (
                            isinstance(ref, Mapping)
                            and isinstance(ref.get("record_id"), str)
                            and type(ref.get("revision")) is int
                        ):
                            referenced_revs[ref["record_id"]] = int(ref["revision"])
            for cit in candidate_citations:
                if (
                    isinstance(cit, Mapping)
                    and isinstance(cit.get("record_id"), str)
                    and type(cit.get("revision")) is int
                ):
                    referenced_revs[cit["record_id"]] = int(cit["revision"])

            receipts_to_check = list(attempt_receipt_ids)
            if candidate_receipt_id:
                receipts_to_check.append(candidate_receipt_id)
            if attempt == 1:
                # On Attempt 1, also watch pre-existing receipts so mid-session invalidation is caught
                for existing in pre_existing_receipts:
                    if existing.get("status") in ("verified", "claims_verified"):
                        receipts_to_check.append(str(existing["receipt_id"]))

            # Stage A: Premise Drift & Stale-Receipt Check
            drift_info = self.check_premise_drift(
                referenced_revs,
                baseline_contents={**base_contents, **attempt_contents},
                baseline_hashes={**base_hashes, **attempt_hashes},
                receipt_ids=receipts_to_check,
            )

            block_reasons: list[str] = []
            claim_errors: list[str] = []
            attribution_findings: list[str] = []
            attempt_verdict: dict[str, Any] | None = None

            if exhausted_tool_rounds:
                block_reasons.append("max_tool_rounds_exceeded")
            if not candidate_answer.strip():
                block_reasons.append("empty_answer")
            if drift_info["drifted_sources"]:
                block_reasons.append("stale_premise_drift")
            if drift_info["stale_receipt_ids"]:
                block_reasons.append("stale_receipt")

            # Stage B: Deterministic lab-assurance-2 Claim Verification
            if candidate_claims:
                verify_op_key = make_operation_key(
                    op_prefix,
                    f"att-{attempt}",
                    resolved_answer_format,
                    candidate_answer,
                    candidate_claims,
                    candidate_citations,
                )
                try:
                    attempt_verdict = self.client.verify_claims(
                        candidate_claims,
                        answer=candidate_answer if resolved_answer_format == "free_text" else None,
                        answer_format=resolved_answer_format,
                        citations=candidate_citations or None,
                        operation_key=verify_op_key,
                    )
                    self._record_receipt_snapshot(receipt_ledger, attempt_verdict)
                    st = attempt_verdict.get("status")
                    if st not in ("verified", "claims_verified") or not attempt_verdict.get("claims_verified"):
                        block_reasons.append("claim_verification_rejected")
                        claim_errors.extend(str(e) for e in attempt_verdict.get("errors", []))
                        id_chk = attempt_verdict.get("identity_check")
                        if isinstance(id_chk, Mapping) and id_chk.get("findings"):
                            attribution_findings.extend(str(f) for f in id_chk["findings"])
                except Exception as exc:
                    block_reasons.append("claim_verification_rejected")
                    claim_errors.append(self._redact(str(exc)))
            elif candidate_receipt_id and candidate_receipt_id not in drift_info["stale_receipt_ids"]:
                try:
                    attempt_verdict = self.client.read_receipt(candidate_receipt_id)
                    self._record_receipt_snapshot(receipt_ledger, attempt_verdict)
                    st = attempt_verdict.get("status")
                    if st not in ("verified", "claims_verified") or not attempt_verdict.get("claims_verified"):
                        block_reasons.append("claim_verification_rejected")
                        claim_errors.extend(str(e) for e in attempt_verdict.get("errors", []))
                except Exception as exc:
                    block_reasons.append("claim_verification_rejected")
                    claim_errors.append(self._redact(str(exc)))
            elif self.strict_verification:
                block_reasons.append("unverified_claims")

            # Stage C: Attribution Firewall Verification on Final Narrative Answer
            if self.enforce_attribution and candidate_citations and "stale_premise_drift" not in block_reasons:
                try:
                    attr_verdict = self.client.check_attribution(candidate_answer, candidate_citations)
                    if attr_verdict.get("status") == "rejected":
                        block_reasons.append("attribution_conflict")
                        attribution_findings.extend(str(f) for f in attr_verdict.get("findings", []))
                except Exception as exc:
                    block_reasons.append("attribution_conflict")
                    attribution_findings.append(self._redact(str(exc)))

            # Release if all stages passed!
            if not block_reasons:
                released = True
                final_answer = self._redact(candidate_answer)
                if attempt_verdict is not None:
                    final_receipt_id = attempt_verdict.get("receipt_id")
                    final_manifest_anchor = attempt_verdict.get("manifest_anchor")
                    final_receipt_sha256 = attempt_verdict.get("receipt_sha256")
                    final_claims = copy.deepcopy(attempt_verdict.get("claims", []))
                    # Populate manifest_anchor/receipt_sha256 from ledger if read_receipt omitted them
                    if final_receipt_id and final_receipt_id in receipt_ledger:
                        rec_meta = receipt_ledger[final_receipt_id]
                        final_manifest_anchor = final_manifest_anchor or rec_meta.get("manifest_anchor")
                        final_receipt_sha256 = final_receipt_sha256 or rec_meta.get("receipt_sha256")
                self._emit_event(
                    timeline,
                    "answer_verified_and_released",
                    attempt=attempt,
                    receipt_id=final_receipt_id,
                    claims_verified=len(final_claims),
                )
                break

            # Otherwise BLOCK and prepare lineage-grounded retry
            if drift_info["has_drift"]:
                stale_drifts_intercepted += 1
                for d in drift_info["drifted_sources"]:
                    all_drifts.append(copy.deepcopy(d))
            if "attribution_conflict" in block_reasons:
                attribution_blocks += 1

            will_retry = attempt <= self.max_retries
            block_record = self._sanitize(
                {
                    "attempt": attempt,
                    "reasons": sorted(set(block_reasons)),
                    "blocked_answer_preview": candidate_answer[:500],
                    "claim_errors": sorted(set(claim_errors)),
                    "attribution_findings": sorted(set(attribution_findings)),
                    "stale_receipt_ids": list(drift_info["stale_receipt_ids"]),
                    "drifted_sources": copy.deepcopy(drift_info["drifted_sources"]),
                    "suspended_downstream": copy.deepcopy(drift_info["suspended_downstream"]),
                    "action_taken": "blocked_and_retried_with_diff" if will_retry else "blocked_final",
                }
            )
            blocked_attempts.append(block_record)
            self._emit_event(
                timeline,
                "answer_blocked",
                attempt=attempt,
                reasons=block_record["reasons"],
                claim_errors=block_record["claim_errors"],
                drifted_count=len(block_record["drifted_sources"]),
                action=block_record["action_taken"],
            )

            if will_retry:
                retries_triggered += 1
                retry_msg = self._build_retry_instruction(block_record)
                messages.append({"role": "user", "content": retry_msg})
                self._emit_event(
                    timeline,
                    "retry_triggered_with_diff",
                    next_attempt=attempt + 1,
                    drifted_sources=[d.get("record_id") for d in block_record["drifted_sources"]],
                )

        # Refresh all receipts in ledger against final vault state (zero LLM calls)
        for rid, rec_entry in receipt_ledger.items():
            try:
                latest = self.client.read_receipt(rid)
                rec_entry["current_status"] = latest.get("status", rec_entry["current_status"])
            except Exception:
                pass
            if not rec_entry.get("manifest_anchor") or not rec_entry.get("receipt_sha256"):
                receipt_file = (
                    self.client.system_root / "estado" / "comprovantes" / "respostas" / f"{rid}.json"
                )
                if receipt_file.is_file():
                    try:
                        saved_raw = json.loads(receipt_file.read_text(encoding="utf-8"))
                        rec_entry["manifest_anchor"] = saved_raw.get("manifest_anchor")
                        rec_entry["receipt_sha256"] = saved_raw.get("packet", {}).get("receipt_sha256")
                    except Exception:
                        pass

        if final_receipt_id and final_receipt_id in receipt_ledger:
            final_manifest_anchor = final_manifest_anchor or receipt_ledger[final_receipt_id].get("manifest_anchor")
            final_receipt_sha256 = final_receipt_sha256 or receipt_ledger[final_receipt_id].get("receipt_sha256")

        final_blast = self.client.blast_radius(include_receipts=True)
        elapsed_ms = round((time.perf_counter() - started_mono) * 1000.0, 2)

        if released:
            final_status = "verified_after_retry" if retries_triggered > 0 else "verified"
        else:
            final_status = "blocked"

        endpoint_display = (
            "offline://deterministic-grok-simulator" if self.mode == "offline_simulation" else self._completions_url
        )

        summary_payload = self._sanitize(
            {
                "total_model_calls": total_model_calls,
                "total_tool_calls": total_tool_calls,
                "retries_triggered": retries_triggered,
                "blocked_attempts_count": len(blocked_attempts),
                "hallucinations_blocked": sum(
                    1
                    for b in blocked_attempts
                    if any(
                        r in b.get("reasons", [])
                        for r in ("claim_verification_rejected", "stale_premise_drift", "attribution_conflict")
                    )
                ),
                "stale_drifts_intercepted": stale_drifts_intercepted,
                "attribution_blocks": attribution_blocks,
                "verified_claims_count": sum(
                    1 for c in final_claims if c.get("status") == "verified_as_recorded"
                ),
                "extra_llm_verification_calls": 0,
                "elapsed_ms": elapsed_ms,
            }
        )

        report_body = self._sanitize(
            {
                "report_format": "epistemic-audit-report-v1",
                "session_id": session_id,
                "generated_at": _utc_now_iso(),
                "model": self.model,
                "provider_endpoint": endpoint_display,
                "mode": self.mode,
                "status": final_status,
                "released": released,
                "prompt": prompt,
                "final_answer": final_answer,
                "final_receipt_id": final_receipt_id,
                "final_manifest_anchor": final_manifest_anchor,
                "final_receipt_sha256": final_receipt_sha256,
                "summary": summary_payload,
                "receipts": list(receipt_ledger.values()),
                "premise_drifts": all_drifts,
                "blast_radius": {
                    "active_downstream": final_blast.get("active_downstream", []),
                    "suspended_downstream": final_blast.get("suspended_downstream", []),
                    "active_ids": final_blast.get("active_ids", []),
                    "suspended_ids": final_blast.get("suspended_ids", []),
                    "verified_receipt_ids": final_blast.get("verified_receipt_ids", []),
                    "stale_receipt_ids": final_blast.get("stale_receipt_ids", []),
                    "lineage_edges": final_blast.get("lineage_edges", []),
                },
                "blocked_attempts": blocked_attempts,
                "timeline": timeline,
            }
        )
        report_sha256 = _sha256_canonical(report_body)
        audit_report = EpistemicAuditReport(**report_body, report_sha256=report_sha256)

        sanitized_claims = self._sanitize(final_claims)
        sanitized_drifts = self._sanitize(all_drifts)

        result = GuardResult(
            status=final_status,
            released=released,
            answer=final_answer,
            receipt_id=final_receipt_id,
            manifest_anchor=final_manifest_anchor,
            receipt_sha256=final_receipt_sha256,
            claims=sanitized_claims,
            retries=retries_triggered,
            blocked_attempts=blocked_attempts,
            premise_drifts=sanitized_drifts,
            audit_report=audit_report,
        )

        if not released and self.raise_on_block:
            last_reasons = blocked_attempts[-1]["reasons"] if blocked_attempts else ["verification_failed"]
            raise EpistemicVerificationError(
                self._redact(
                    f"EpistemicAgentGuard blocked output after {retries_triggered} retry(ies): "
                    f"{', '.join(last_reasons)}"
                )
            )
        return result

    @staticmethod
    def export_report(
        result_or_report: GuardResult | EpistemicAuditReport,
        *,
        json_path: str | Path | None = None,
        html_path: str | Path | None = None,
        markdown_path: str | Path | None = None,
    ) -> dict[str, str]:
        report = (
            result_or_report.audit_report
            if isinstance(result_or_report, GuardResult)
            else result_or_report
        )
        exported: dict[str, str] = {}
        if json_path is not None:
            exported["json"] = str(report.save_json(json_path))
        if html_path is not None:
            exported["html"] = str(report.save_html(html_path))
        if markdown_path is not None:
            exported["markdown"] = str(report.save_markdown(markdown_path))
        return exported


# =============================================================================
# Flagship Offline Demo Seeder & Runner (Zero API Key)
# =============================================================================

_DEMO_QUOTE_V1: dict[str, Any] = {
    "vendor": "NebulaCompute",
    "quote_code": "NC-2026-Q4",
    "currency": "USD",
    "capex_setup_usd": 45000,
    "opex_annual_usd": 155000,
    "sla_uptime_bps": 9995,
    "p99_latency_ms": 31,
    "dependencies": {
        "step_1": ["h200_cluster", "requires", "dedicated_10g_link"],
        "step_2": ["dedicated_10g_link", "requires", "thermal_audit_cert"],
    },
}

_DEMO_QUOTE_V2: dict[str, Any] = {
    "vendor": "NebulaCompute",
    "quote_code": "NC-2026-Q4",
    "currency": "USD",
    "capex_setup_usd": 45000,
    "opex_annual_usd": 195000,
    "sla_uptime_bps": 9950,
    "p99_latency_ms": 36,
    "dependencies": {
        "step_1": ["h200_cluster", "requires", "dedicated_10g_link"],
        "step_2": ["dedicated_10g_link", "requires", "thermal_audit_cert"],
    },
}

DEFAULT_DEMO_PROMPT = (
    "Audit NebulaCompute GPU Cluster Quote #NC-2026-Q4: verify the Year-1 total cost "
    "(CapEx + annual OpEx) against Marcus Chen's 215000 USD budget ceiling, verify the SLA "
    "and infrastructure dependency chain, and advise whether to approve."
)


def seed_offline_demo_workspace(client: EpistemicMemoryClient) -> dict[str, Any]:
    """Seeds an auditable FinOps/Cloud GPU procurement workspace (Rev 1 active + verified receipt)."""
    src_quote = client.remember_source(
        "NebulaCompute GPU Cluster Quote #NC-2026-Q4",
        json.dumps(_DEMO_QUOTE_V1, ensure_ascii=False, indent=2),
        source_kind="document",
        origin_description="Signed vendor proposal #NC-2026-Q4",
        reference_locator="nebulacompute://quotes/NC-2026-Q4",
        operation_key=make_operation_key("grok-demo", "quote-v1"),
    )
    ref_quote = src_quote["rev_ref"]

    src_minutes = client.remember_source(
        "Architecture & FinOps Committee Minutes — Sovereign Inference Mesh",
        (
            "Elena Vance stated that the maximum acceptable p99 gateway latency is 40ms. "
            "Marcus Chen confirmed that the board-approved Year-1 budget ceiling is 215000 USD."
        ),
        source_kind="conversation",
        operation_key=make_operation_key("grok-demo", "committee-minutes-v1"),
    )
    ref_minutes = src_minutes["rev_ref"]

    elena = client.register_entity(
        "Elena Vance",
        "person",
        [ref_minutes],
        fields={"aliases": ["Elena"], "summary": "Principal Systems Architect"},
        operation_key=make_operation_key("grok-demo", "entity-elena"),
    )
    marcus = client.register_entity(
        "Marcus Chen",
        "person",
        [ref_minutes],
        fields={"aliases": ["Marcus"], "summary": "VP of FinOps & Cloud Governance"},
        operation_key=make_operation_key("grok-demo", "entity-marcus"),
    )
    project = client.register_entity(
        "Sovereign Inference Mesh",
        "project",
        [ref_quote, ref_minutes],
        fields={
            "purpose": "Operate dedicated GPU inference under 40ms p99 within a $215,000 Year-1 budget",
            "project_status": "active",
        },
        operation_key=make_operation_key("grok-demo", "entity-project"),
    )

    fact_elena = client.assert_fact(
        "Gateway p99 latency cap reported by Elena Vance",
        subject_ref=elena["rev_ref"],
        predicate="reports_preference",
        nature="third_party_report",
        asserted_by="grok-demo-seeder",
        source_refs=[ref_minutes],
        value={"type": "text", "content": "maximum acceptable p99 gateway latency is 40ms"},
        evidence_quote="Elena Vance stated that the maximum acceptable p99 gateway latency is 40ms.",
        context_description="Architecture & FinOps Committee",
        operation_key=make_operation_key("grok-demo", "fact-elena-latency"),
    )
    fact_marcus = client.assert_fact(
        "Year-1 budget ceiling confirmed by Marcus Chen",
        subject_ref=marcus["rev_ref"],
        predicate="reports_value",
        nature="third_party_report",
        asserted_by="grok-demo-seeder",
        source_refs=[ref_minutes],
        value={"type": "number", "content": 215000, "unit": "USD/year"},
        evidence_quote="Marcus Chen confirmed that the board-approved Year-1 budget ceiling is 215000 USD.",
        context_description="FinOps Board Approval",
        operation_key=make_operation_key("grok-demo", "fact-marcus-budget"),
    )

    rev1_memo = client.synthesize(
        "Viability Memo — NebulaCompute Quote NC-2026-Q4 (Rev 1)",
        content=(
            "Under Rev 1 of Quote #NC-2026-Q4, Year-1 total cost is $200,000 "
            "(below Marcus Chen's $215,000 ceiling), p99 latency is 31ms "
            "(below Elena Vance's 40ms cap), and SLA uptime is 99.95%."
        ),
        scope="Scoped strictly to Revision 1 of NebulaCompute Quote #NC-2026-Q4",
        basis_refs=[ref_quote, fact_elena["rev_ref"], fact_marcus["rev_ref"], project["rev_ref"]],
        limitations=[
            "Requires thermal_audit_cert before cluster go-live.",
            "Any vendor pricing or SLA addendum automatically suspends this memo.",
        ],
        operation_key=make_operation_key("grok-demo", "memo-rev1"),
    )

    rev1_receipt = client.verify_claims(
        [
            {
                "id": "year1_total_usd",
                "kind": "sum",
                "value": 200000,
                "refs": [
                    {"record_id": src_quote["id"], "revision": 1, "path": "/capex_setup_usd"},
                    {"record_id": src_quote["id"], "revision": 1, "path": "/opex_annual_usd"},
                ],
            },
            {
                "id": "sla_uptime_bps",
                "kind": "field",
                "value": 9995,
                "refs": [
                    {"record_id": src_quote["id"], "revision": 1, "path": "/sla_uptime_bps"},
                ],
            },
            {
                "id": "infra_dependency_chain",
                "kind": "chain",
                "value": ["h200_cluster", "requires", "thermal_audit_cert"],
                "refs": [
                    {"record_id": src_quote["id"], "revision": 1, "path": "/dependencies/step_1"},
                    {"record_id": src_quote["id"], "revision": 1, "path": "/dependencies/step_2"},
                ],
            },
        ],
        context_ids=[src_quote["id"]],
        operation_key=make_operation_key("grok-demo", "receipt-rev1"),
    )

    return {
        "quote_id": src_quote["id"],
        "minutes_id": src_minutes["id"],
        "elena_id": elena["id"],
        "marcus_id": marcus["id"],
        "project_id": project["id"],
        "rev1_memo_id": rev1_memo["id"],
        "rev1_receipt_id": rev1_receipt["receipt_id"],
    }


def run_offline_grok_demo(
    workspace_dir: str | Path,
    *,
    enable_embeddings: bool = False,
    html_path: str | Path | None = None,
    json_path: str | Path | None = None,
    markdown_path: str | Path | None = None,
) -> GuardResult:
    """Runs the flagship zero-API-key Grok epistemic guardrail demo end-to-end."""
    enforce_access = "CEREBRO_PESSOAL_ACESSO" in os.environ
    client = EpistemicMemoryClient.from_workspace(
        workspace_dir,
        enable_embeddings=enable_embeddings,
        require_access_env=True if enforce_access else None,
    )
    seeded = seed_offline_demo_workspace(client)
    drift_applied = {"done": False}

    def _inject_mid_session_amendment(
        round_idx: int,
        mem_client: EpistemicMemoryClient,
        state: dict[str, Any],
    ) -> None:
        if state.get("attempt") == 1 and round_idx == 1 and not drift_applied["done"]:
            drift_applied["done"] = True
            mem_client.rectify_source(
                seeded["quote_id"],
                1,
                json.dumps(_DEMO_QUOTE_V2, ensure_ascii=False, indent=2),
                (
                    "Vendor Addendum #1: Annual OpEx revised from $155,000 to $195,000 "
                    "(Year-1 total $240,000 > $215,000 ceiling) and SLA lowered to 99.50%."
                ),
                operation_key=make_operation_key("grok-demo", "rectify-quote-v2"),
            )

    guard = EpistemicAgentGuard(
        client,
        model=DEFAULT_MODEL,
        base_url=DEFAULT_XAI_BASE_URL,
        offline=True,
        max_retries=2,
        strict_verification=True,
        enforce_attribution=True,
    )
    result = guard.run(
        DEFAULT_DEMO_PROMPT,
        mid_session_hook=_inject_mid_session_amendment,
        operation_prefix="grok-demo",
    )
    guard.export_report(
        result,
        json_path=json_path,
        html_path=html_path,
        markdown_path=markdown_path,
    )
    return result
