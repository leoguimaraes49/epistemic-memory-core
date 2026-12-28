#!/usr/bin/env python3
"""CLI e Inicializador do Epistemic HTTP Gateway & Live Lineage Graph Explorer."""
from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[2]
IS_REPO_CLONE = (APP_ROOT / "src" / "nucleo.py").is_file()
if IS_REPO_CLONE and str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from apps.http_gateway.server import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    EpistemicGatewayRuntime,
    bootstrap_gateway_workspace,
    create_gateway_server,
)



EXIT_ACCESS_NOT_CONFIGURED = 64
EXIT_PORT_BUSY = 75


def _port_in_use(host: str, port: int) -> bool:
    """Confere se já existe alguém escutando, antes de abrir o cofre para gravação."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        return probe.connect_ex((host, port)) == 0


def _port_busy_message(host: str, port: int) -> str:
    return (
        f"ERRO: a porta {port} foi pedida explicitamente e já está em uso em {host}. "
        "O gateway não troca de porta calado; pare o processo atual ou escolha outra porta."
    )


class _RedactingStream:
    """Proxy de stdout/stderr: o token do operador nunca sai em log.

    Defesa em profundidade: mesmo que um print futuro, uma dependência ou um traceback tente exibir o token, o valor
    exato é substituído por <redacted> antes de chegar ao journal/arquivo.
    """

    def __init__(self, wrapped: Any, secrets: Any = ()) -> None:
        object.__setattr__(self, "_wrapped", wrapped)
        object.__setattr__(self, "_secrets", [s for s in secrets if s])

    def add_secret(self, value: Any) -> None:
        if value and value not in self._secrets:
            self._secrets.append(value)

    def _scrub(self, text: Any) -> Any:
        if isinstance(text, str):
            for secret in self._secrets:
                if secret in text:
                    text = text.replace(secret, "<redacted>")
        return text

    def write(self, text: Any) -> Any:
        return self._wrapped.write(self._scrub(text))

    def writelines(self, lines: Any) -> None:
        self._wrapped.writelines([self._scrub(line) for line in lines])

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_wrapped"), name)


def seed_sample_graph(runtime: EpistemicGatewayRuntime) -> dict[str, Any]:
    """Popula um grafo demonstrativo completo (fonte -> entidade -> afirmação -> síntese -> recibo)."""
    src_quote = runtime.create_source(
        {
            "operation_key": "cli-seed-cotacao-v1",
            "title": "Cotação Gateway Cloud #GW-2026",
            "source_kind": "document",
            "content": json.dumps(
                {
                    "fornecedor": "VortexCloud",
                    "capex_brl": 35000,
                    "opex_anual_brl": 145000,
                    "sla_bps": 9995,
                    "etapas": {
                        "p1": ["gateway_api", "requires", "malha_mtls"],
                        "p2": ["malha_mtls", "requires", "auditoria_soc2"],
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
        }
    )
    src_ata = runtime.create_source(
        {
            "operation_key": "cli-seed-ata-v1",
            "title": "Ata do Comitê de Engenharia de Plataforma",
            "source_kind": "conversation",
            "content": "Beatriz Nogueira confirmou que o orçamento anual aprovado para o gateway é 200000 reais.",
        }
    )
    ref_quote = src_quote["rev_ref"]
    ref_ata = src_ata["rev_ref"]

    beatriz = runtime.create_or_update_knowledge(
        {
            "operation_key": "cli-seed-ent-beatriz",
            "record_type": "entity",
            "title": "Beatriz Nogueira",
            "payload": {
                "entity_kind": "person",
                "display_name": "Beatriz Nogueira",
                "aliases": ["Beatriz"],
                "identity_status": "identified",
                "origin_refs": [ref_ata],
            },
        }
    )
    assertion = runtime.create_or_update_knowledge(
        {
            "operation_key": "cli-seed-assert-orcamento",
            "record_type": "assertion",
            "title": "Orçamento anual confirmado por Beatriz Nogueira",
            "payload": {
                "subject_ref": beatriz["rev_ref"],
                "predicate": "reports_value",
                "nature": "third_party_report",
                "asserted_by": "http_gateway_cli",
                "source_refs": [ref_ata],
                "value": {"type": "number", "content": 200000, "unit": "BRL"},
                "attribution_evidence": {
                    "source_ref": ref_ata,
                    "quote": "Beatriz Nogueira confirmou que o orçamento anual aprovado para o gateway é 200000 reais.",
                },
                "context_description": "Comitê de Engenharia de Plataforma",
            },
        }
    )
    synthesis = runtime.create_or_update_knowledge(
        {
            "operation_key": "cli-seed-syn-parecer",
            "record_type": "synthesis",
            "title": "Parecer de Viabilidade VortexCloud (Rev 1)",
            "payload": {
                "synthesis_kind": "knowledge_summary",
                "content": "Custo de 1º ano (R$ 180.000) enquadra-se no teto de R$ 200.000 confirmado por Beatriz Nogueira.",
                "scope": "Cotação #GW-2026 Rev 1 + Ata Comitê Rev 1",
                "basis_refs": [ref_quote, assertion["rev_ref"]],
                "limitations": ["Qualquer reajuste da cotação invalida automaticamente este parecer."],
                "coverage_status": "supported_within_scope",
                "as_of": "2026-11-17",
            },
        }
    )
    receipt = runtime.verify_claims(
        {
            "operation_key": "cli-seed-receipt-v1",
            "claims": [
                {
                    "id": "custo_primeiro_ano_brl",
                    "kind": "sum",
                    "value": 180000,
                    "refs": [
                        {"record_id": ref_quote["record_id"], "revision": 1, "path": "/capex_brl"},
                        {"record_id": ref_quote["record_id"], "revision": 1, "path": "/opex_anual_brl"},
                    ],
                },
                {
                    "id": "cadeia_seguranca",
                    "kind": "chain",
                    "value": ["gateway_api", "requires", "auditoria_soc2"],
                    "refs": [
                        {"record_id": ref_quote["record_id"], "revision": 1, "path": "/etapas/p1"},
                        {"record_id": ref_quote["record_id"], "revision": 1, "path": "/etapas/p2"},
                    ],
                },
            ],
        }
    )
    return {
        "quote_source_id": ref_quote["record_id"],
        "ata_source_id": ref_ata["record_id"],
        "person_id": beatriz["record"]["id"],
        "assertion_id": assertion["record"]["id"],
        "synthesis_id": synthesis["record"]["id"],
        "receipt_id": receipt["receipt_id"],
    }


def _run_http_demo(runtime: EpistemicGatewayRuntime, token: str | None) -> dict[str, Any]:
    server = create_gateway_server(runtime, host="127.0.0.1", port=0, api_token=token)
    port = server.server_address[1]
    bearer = server.api_token  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {bearer}", "Accept": "application/json"}
        raw = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    try:
        seeded = seed_sample_graph(runtime)
        _, health_before = call("GET", "/api/v1/health")
        _, search_before = call("POST", "/api/v1/search", {"query": "VortexCloud orçamento", "limit": 8})
        current_rev = runtime.store.read(seeded["quote_source_id"])["revision"]
        if current_rev == 1:
            _, rect_out = call(
                "POST",
                "/api/v1/sources/rectify",
                {
                    "operation_key": "cli-demo-rectify-v2",
                    "record_id": seeded["quote_source_id"],
                    "expected_revision": 1,
                    "reason": "Reajuste contratual do fornecedor elevou OpEx anual para R$ 190.000.",
                    "content": json.dumps(
                        {
                            "fornecedor": "VortexCloud",
                            "capex_brl": 35000,
                            "opex_anual_brl": 190000,
                            "sla_bps": 9990,
                            "etapas": {
                                "p1": ["gateway_api", "requires", "malha_mtls"],
                                "p2": ["malha_mtls", "requires", "auditoria_soc2"],
                            },
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                },
            )
        else:
            rect_out = {"newly_suspended_ids": [], "stale_receipt_ids": []}
        _, lineage_after = call("GET", f"/api/v1/lineage/{seeded['quote_source_id']}")
        _, graph_after = call("GET", "/api/v1/graph?include_superseded=true")
        return {
            "status": "ok",
            "ephemeral_port": port,
            "seeded": seeded,
            "active_before_rectification": health_before["counts"]["active_records"],
            "search_mode": search_before["mode"],
            "newly_suspended_ids": rect_out["newly_suspended_ids"],
            "stale_receipt_ids": rect_out["stale_receipt_ids"],
            "lineage_impact": lineage_after["impact"],
            "graph_counts_after": graph_after["counts"],
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def main(argv: list[str] | None = None) -> int:
    default_ws_base = APP_ROOT if IS_REPO_CLONE else Path.cwd()
    parser = argparse.ArgumentParser(
        description="Epistemic HTTP Gateway & Live Lineage Graph Explorer (REST JSON v1 + SVG UI)."
    )
    parser.add_argument(
        "--workspace",
        default=str(default_ws_base / "testes_temporarios" / "http-gateway-demo"),
        help="Diretório isolado do workspace (padrão: testes_temporarios/http-gateway-demo)",
    )
    parser.add_argument(
        "--no-embeddings",
        action="store_true",
        help="Desativa explicitamente o carregamento local do modelo vetorial ONNX E5",
    )
    parser.add_argument(
        "--token",
        "--api-token",
        dest="token",
        default=None,
        help="Token Bearer de operador ('read_write') da API REST (ou EMC_GATEWAY_TOKEN; gerado por sessão se omitido)",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Cria um subdiretório descartável exclusivo dentro de --workspace e remove apenas ele ao finalizar",
    )

    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="Inicia o servidor HTTP Gateway local (padrão 127.0.0.1:8095)")
    p_serve.add_argument("--host", default=DEFAULT_HOST)
    p_serve.add_argument(
        "--port",
        type=int,
        default=None,
        help=(
            f"Porta de escuta. Sem este argumento usa {DEFAULT_PORT} e, se ocupada, tenta as seguintes. "
            "Porta pedida explicitamente nunca é trocada: se estiver ocupada, a subida falha (código 75)."
        ),
    )
    p_serve.add_argument("--api-token", dest="serve_token", default=None, help="Token Bearer de operador ('read_write')")
    p_serve.add_argument("--seed-demo", action="store_true", help="Popula registros iniciais de demonstração")

    sub.add_parser("health", help="Exibe JSON de saúde, geração e contagens do workspace")
    sub.add_parser("graph", help="Exporta JSON completo do grafo epistemológico e revisões superadas")

    p_lin = sub.add_parser("lineage", help="Inspeciona linhagem upstream/downstream de um registro")
    p_lin.add_argument("record_id")

    sub.add_parser("demo", help="Executa demonstração ponta a ponta via HTTP real em porta efêmera")

    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 1

    effective_token = getattr(args, "serve_token", None) or args.token
    _redactor_out = _RedactingStream(sys.stdout, {effective_token, os.environ.get('EMC_GATEWAY_TOKEN', '')})
    _redactor_err = _RedactingStream(sys.stderr, {effective_token, os.environ.get('EMC_GATEWAY_TOKEN', '')})
    sys.stdout = _redactor_out  # type: ignore[assignment]
    sys.stderr = _redactor_err  # type: ignore[assignment]
    if effective_token:
        print('AVISO: token via linha de comando fica visível na lista de processos; '
              'prefira a variável de ambiente EMC_GATEWAY_TOKEN.', file=sys.stderr)
    if args.cmd == "serve" and os.environ.get("CEREBRO_PESSOAL_ACESSO") != "permitido":
        print(
            "ERRO: defina CEREBRO_PESSOAL_ACESSO=permitido antes de subir o gateway. "
            "Sem isso ele responderia HTTP 403 a tudo, até com o token certo.",
            file=sys.stderr,
            flush=True,
        )
        return EXIT_ACCESS_NOT_CONFIGURED
    raw_ws = Path(args.workspace).resolve()
    parent_existed = raw_ws.exists()
    run_dir: Path | None = None

    def _cleanup_disposable_run() -> bool:
        nonlocal run_dir
        if not args.cleanup or run_dir is None:
            return False
        target = run_dir
        run_dir = None
        shutil.rmtree(target, ignore_errors=True)
        if not parent_existed:
            try:
                raw_ws.rmdir()
            except OSError:
                pass
        return not target.exists()

    try:
        if args.cleanup:
            raw_ws.mkdir(parents=True, exist_ok=True)
            run_dir = Path(tempfile.mkdtemp(prefix="emc-gw-demo-", dir=raw_ws))
            effective_ws = run_dir
        else:
            effective_ws = raw_ws

        sys_root, vault_root = bootstrap_gateway_workspace(effective_ws, authorize=True)
        runtime = EpistemicGatewayRuntime(
            sys_root,
            vault_root,
            enable_embeddings=not args.no_embeddings,
        )

        if args.cmd == "health":
            print(json.dumps(runtime.health(), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "graph":
            print(json.dumps(runtime.graph(include_superseded=True), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "lineage":
            print(json.dumps(runtime.lineage(args.record_id), ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "demo":
            report = _run_http_demo(runtime, effective_token)
            cleaned = _cleanup_disposable_run()
            report["workspace"] = str(effective_ws)
            report["workspace_cleaned_up"] = cleaned
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "serve":
            explicit_port = args.port is not None
            base_port = args.port if explicit_port else DEFAULT_PORT
            if explicit_port and base_port != 0 and _port_in_use(args.host, base_port):
                print(_port_busy_message(args.host, base_port), file=sys.stderr, flush=True)
                return EXIT_PORT_BUSY
            if args.seed_demo:
                seed_sample_graph(runtime)
            max_tries = 1 if explicit_port else 20
            last_err: OSError | None = None
            for idx in range(max_tries):
                candidate_port = base_port + idx
                if candidate_port > 65535:
                    break
                try:
                    srv = create_gateway_server(
                        runtime, host=args.host, port=candidate_port, api_token=effective_token
                    )
                except OSError as exc:
                    last_err = exc
                    continue
                bound_port = srv.server_address[1]
                _redactor_out.add_secret(getattr(srv, 'api_token', None))
                _redactor_err.add_secret(getattr(srv, 'api_token', None))
                _redactor_out.add_secret(getattr(srv, 'ui_token', None))
                _redactor_err.add_secret(getattr(srv, 'ui_token', None))
                print(f"Epistemic HTTP Gateway ativo em: http://{args.host}:{bound_port}", flush=True)
                print(f"Workspace isolado: {effective_ws}", flush=True)
                print("Sessão UI (GET /): escopo 'read_only' (inspeção de grafo e linhagem)", flush=True)
                # O token do operador não é exibido: ele acabaria no log do sistema.
                try:
                    srv.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    srv.server_close()
                return 0
            if explicit_port and last_err is not None and last_err.errno == errno.EADDRINUSE:
                print(_port_busy_message(args.host, base_port), file=sys.stderr, flush=True)
                return EXIT_PORT_BUSY
            raise OSError(f"Nenhuma porta local disponível a partir de {base_port}") from last_err

        parser.print_help()
        return 1
    finally:
        _cleanup_disposable_run()


if __name__ == "__main__":
    raise SystemExit(main())
