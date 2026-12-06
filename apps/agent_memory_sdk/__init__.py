"""Epistemic Agent Memory SDK — Adaptador in-process, Function-Calling e Guardrail Epistêmico."""
from __future__ import annotations

from .client import (
    EpistemicAccessDeniedError,
    EpistemicMemoryClient,
    ErrorCode,
    bootstrap_workspace_env,
    make_operation_key,
)

__version__ = "0.5.7"

__all__ = [
    "__version__",
    "EpistemicAccessDeniedError",
    "EpistemicMemoryClient",
    "ErrorCode",
    "bootstrap_workspace_env",
    "make_operation_key",
]

try:
    from .grok_guard import (
        ALLOWED_LOOPBACK_HOSTS,
        ALLOWED_REMOTE_HOSTS,
        DEFAULT_MODEL,
        DEFAULT_OPENAI_BASE_URL,
        DEFAULT_XAI_BASE_URL,
        EndpointValidationError,
        EpistemicAgentGuard,
        EpistemicAuditReport,
        EpistemicGuardError,
        EpistemicVerificationError,
        GuardResult,
        TransportError,
        redact_secrets,
        run_offline_grok_demo,
        seed_offline_demo_workspace,
        validate_endpoint_url,
    )
except ModuleNotFoundError as _exc:
    if _exc.name not in ("apps.agent_memory_sdk.grok_guard", "grok_guard"):
        raise
else:
    __all__.extend(
        [
            "ALLOWED_LOOPBACK_HOSTS",
            "ALLOWED_REMOTE_HOSTS",
            "DEFAULT_MODEL",
            "DEFAULT_OPENAI_BASE_URL",
            "DEFAULT_XAI_BASE_URL",
            "EndpointValidationError",
            "EpistemicAgentGuard",
            "EpistemicAuditReport",
            "EpistemicGuardError",
            "EpistemicVerificationError",
            "GuardResult",
            "TransportError",
            "redact_secrets",
            "run_offline_grok_demo",
            "seed_offline_demo_workspace",
            "validate_endpoint_url",
        ]
    )
