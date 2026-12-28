"""Servidor Web Local Interativo do Epistemic Dossier Studio (100% Python stdlib).

Inclui proteção contra DNS Rebinding (validação de `Host`), proteção CSRF por
token de sessão (`X-Dossie-Token`) + `Origin`/`Sec-Fetch-Site`, teto de payload
e execução concorrente via `ThreadingHTTPServer`.
"""
from __future__ import annotations

from collections import deque
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

from .scenarios import SCENARIO_CATALOG, load_scenario, simulate_premise_change

if TYPE_CHECKING:
    from .engine_adapter import DossieWorkspace

MAX_BODY_BYTES = 65536
_MAX_DRAIN_BYTES = 262144
_DRAIN_CHUNK_BYTES = 16384
DEFAULT_RATE_LIMIT_REQUESTS = 300
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
_ALLOWED_HOST_RE = re.compile(r"^(?:127\.0\.0\.1|localhost|\[::1\])(?::([1-9]\d{0,4}))?$", re.I)


class RateLimiter:
    """Limitador de taxa em janela deslizante thread-safe usando apenas stdlib."""

    def __init__(
        self,
        max_requests: int = DEFAULT_RATE_LIMIT_REQUESTS,
        window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
    ) -> None:
        if type(max_requests) is not int or max_requests < 1:
            raise ValueError("max_requests deve ser inteiro positivo")
        if not isinstance(window_seconds, (int, float)) or isinstance(window_seconds, bool) or not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError("window_seconds deve ser número finito positivo")
        self.max_requests = max_requests
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str = "default") -> tuple[bool, int, float]:
        with self._lock:
            now = time.monotonic()
            cutoff = now - self.window_seconds
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= 1024:
                    stale_keys = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
                    for stale in stale_keys:
                        self._buckets.pop(stale, None)
                    if len(self._buckets) >= 1024:
                        return False, 0, self.window_seconds
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(0.0, self.window_seconds - (now - bucket[0]))
                return False, 0, retry_after
            bucket.append(now)
            return True, max(0, self.max_requests - len(bucket)), 0.0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

STUDIO_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Dossiê de decisão · Epistemic Memory Core</title>
<style>
  :root {
    color-scheme: light dark;
    --paper: #ffffff; --wash: #f4f6f8; --rule: #cfd6dd; --ink: #1f2328; --soft: #59636e;
    --red: #c62828; --blue: #1f5fbf; --on-blue: #ffffff;
    --serif: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif;
    --sans: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --paper: #0d1117; --wash: #161b22; --rule: #3d444d; --ink: #e6edf3; --soft: #9198a1;
      --red: #ff7b72; --blue: #79b8ff; --on-blue: #0d1117;
    }
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: var(--sans); background: var(--paper); color: var(--ink); line-height: 1.5; padding: 28px 24px 56px; }
  h1, h2, h3 { font-family: var(--serif); line-height: 1.25; }
  h1 { font-size: 1.75rem; }
  h2 { font-size: 1.2rem; }
  h3 { font-size: 1rem; }
  code, .mono, pre { font-family: var(--mono); font-size: 0.82rem; }
  :focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  button { font: inherit; font-size: 0.9rem; font-weight: 600; padding: 7px 13px; border-radius: 3px; cursor: pointer; background: var(--blue); color: var(--on-blue); border: 1px solid var(--blue); }
  button.sec, button.btn-outline { background: none; color: var(--ink); border-color: var(--rule); }
  button.sec:hover, button.btn-outline:hover { border-color: var(--ink); }
  button.warn { background: none; color: var(--red); border-color: var(--red); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input, select, textarea { width: 100%; font: inherit; font-size: 0.9rem; background: var(--paper); color: var(--ink); border: 1px solid var(--rule); border-radius: 3px; padding: 7px 10px; margin-bottom: 9px; }
  textarea { font-family: var(--mono); font-size: 0.82rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
  th, td { text-align: left; vertical-align: top; padding: 9px 14px 9px 0; border-bottom: 1px solid var(--rule); }
  th { color: var(--soft); font-weight: 500; }
  pre { background: var(--wash); padding: 12px 14px; overflow: auto; max-height: 340px; white-space: pre-wrap; }
  .wrap { max-width: 1160px; margin: 0 auto; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: end; gap: 16px; margin-bottom: 22px; }
  h2 { margin-bottom: 10px; }
  .sub { font-size: 0.9rem; color: var(--soft); }
  .pill { font-size: 0.86rem; font-weight: 600; color: var(--soft); }
  .pill-ok { color: var(--blue); }
  .pill-warn, .pill-danger { color: var(--red); }
  .withdrawn strong { text-decoration: line-through; text-decoration-color: var(--red); text-decoration-thickness: 2px; }
  td strong { font-family: var(--serif); font-size: 1rem; }
  .facts { display: flex; flex-wrap: wrap; gap: 14px 52px; padding: 14px 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); margin-bottom: 26px; }
  .facts dt { font-size: 0.88rem; color: var(--soft); }
  .facts dd { font-size: 1.35rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
  .grid-2 { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 40px; margin: 28px 0; }
  @media (max-width: 900px) { .grid-2 { grid-template-columns: 1fr; } }
  h2.next { margin-top: 30px; }
  #event { border-left: 3px solid var(--blue); padding: 2px 0 2px 14px; max-width: 80ch; }
  #event.bad { border-color: var(--red); }
  #event details { margin-top: 6px; }
  #event summary { font-size: 0.86rem; color: var(--soft); cursor: pointer; }
  button.link { background: none; border: 0; color: inherit; padding: 0; font: inherit; text-align: left; text-decoration: underline; text-underline-offset: 3px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Dossiê de decisão</h1>
      <p class="sub">Veja em que cada decisão se apoia e o que cai quando uma premissa muda. <span id="emb-pill">Verificando…</span></p>
    </div>
    <button class="sec" onclick="refreshAll()">Atualizar</button>
  </header>

  <dl class="facts">
    <div><dt>Registros</dt><dd id="kpi-total">–</dd></div>
    <div><dt>Em uso</dt><dd id="kpi-active">–</dd></div>
    <div><dt>Suspensos</dt><dd style="color:var(--red)" id="kpi-stale">–</dd></div>
    <div><dt>Comprovantes válidos</dt><dd id="kpi-receipts">–</dd></div>
  </dl>

  <section>
    <h2>Escolha um caso e mude uma premissa</h2>
    <div class="btn-row">
      <button class="sec" onclick="loadScenario('engenharia_cotacao')">Cotação de GPU</button>
      <button class="sec" onclick="loadScenario('juridico_contrato')">Contrato e aditivos</button>
      <button class="sec" onclick="loadScenario('pesquisa_decisao')">Pesquisa com avaliação</button>
      <button class="warn" onclick="simulateMutation()">Mudar a premissa deste caso</button>
      <button class="sec" onclick="testAttributionFirewall()">Atribuir uma fala à pessoa errada</button>
    </div>
    <p class="sub" id="active-scenario-label"></p>
    <div id="event" hidden>
      <p id="event-text"></p>
      <details><summary>Resposta completa</summary><pre id="event-raw"></pre></details>
    </div>
  </section>

  <div class="grid-2">
    <section>
      <h2>Registros</h2>
      <div id="nodes-container">Carregando…</div>
    </section>
    <section>
      <h2>Buscar</h2>
      <div style="display:flex;gap:8px;margin-bottom:10px">
        <input id="q-input" aria-label="Buscar" placeholder="Termo, cláusula ou pessoa" style="margin:0" onkeydown="if(event.key==='Enter') runSearch()">
        <button onclick="runSearch()">Buscar</button>
      </div>
      <div id="search-box" class="sub">O que está suspenso não aparece na busca.</div>
      <h2 class="next">Comprovantes</h2>
      <div id="receipts-container"></div>

      <h2 class="next">Corrigir uma fonte</h2>
      <input id="rect-id" aria-label="ID da fonte" placeholder="Clique numa fonte da lista para preencher">
      <input id="rect-rev" type="number" value="1" aria-label="Revisão atual">
      <input id="rect-reason" aria-label="Motivo" placeholder="Motivo da correção">
      <textarea id="rect-content" rows="4" aria-label="Novo conteúdo" placeholder="Novo conteúdo completo"></textarea>
      <button class="warn" onclick="submitRectification()">Corrigir fonte</button>

      <h2 class="next">Registrar uma fonte</h2>
      <input id="src-title" aria-label="Título" placeholder="Título">
      <select id="src-kind" aria-label="Tipo de fonte">
        <option value="document">Documento ou contrato</option>
        <option value="conversation">Ata ou conversa</option>
        <option value="publication">Publicação</option>
      </select>
      <textarea id="src-content" rows="4" aria-label="Conteúdo" placeholder="Conteúdo, em texto ou JSON"></textarea>
      <input id="src-key" aria-label="Chave" placeholder="Chave para não gravar duas vezes (opcional)">
      <button onclick="submitSource()">Registrar fonte</button>
    </section>
  </div>
</div>

<script>
const STUDIO_TOKEN = "__STUDIO_CSRF_TOKEN__";
let currentScenario = "engenharia_cotacao";

function esc(v) {
  const d = document.createElement("span");
  d.textContent = String(v ?? "");
  return d.innerHTML;
}

async function api(path, method = "GET", body = null) {
  const opts = { method, headers: {} };
  if (method !== "GET") {
    opts.headers["Content-Type"] = "application/json";
    opts.headers["X-Dossie-Token"] = STUDIO_TOKEN;
    opts.body = JSON.stringify(body || {});
  }
  const r = await fetch(path, opts);
  return await r.json();
}

function report(text, res, bad = false) {
  const failed = res.status && !["ok", "confirmed", "created", "updated"].includes(res.status);
  document.getElementById("event").hidden = false;
  document.getElementById("event").className = bad || failed ? "bad" : "";
  document.getElementById("event-text").textContent = failed && !bad ? "Não foi feito: " + (res.reason || res.error || res.status) : text;
  document.getElementById("event-raw").textContent = JSON.stringify(res, null, 2);
}

function suspendedText(result) {
  const titles = ((result || {}).newly_suspended_records || []).map(r => r.title);
  if (!titles.length) return "A fonte ganhou uma nova revisão. Nada dependia dela.";
  return `A fonte ganhou uma nova revisão. Saíram de uso ${titles.length}: ${titles.join("; ")}.`;
}

function selectSourceForRect(id, rev) {
  document.getElementById("rect-id").value = id;
  document.getElementById("rect-rev").value = rev;
}

async function refreshAll() {
  const snap = await api("/api/snapshot");
  if (snap.status !== "ok") return;
  document.getElementById("kpi-total").textContent = snap.total_records;
  document.getElementById("kpi-active").textContent = snap.active_records;
  document.getElementById("kpi-stale").textContent = snap.stale_records;
  const validRec = snap.receipts.filter(r => r.status === "verified").length;
  document.getElementById("kpi-receipts").textContent = `${validRec} de ${snap.receipts.length}`;
  document.getElementById("emb-pill").textContent = snap.embeddings_active ? "Busca por texto, ligações e vetores." : "Busca por texto e ligações.";

  if (!snap.nodes.length) {
    document.getElementById("nodes-container").innerHTML = '<p class="sub">Nada aqui ainda. Escolha um caso acima ou registre uma fonte.</p>';
  } else {
    let h = '<table><thead><tr><th>Registro</th><th>Revisão</th><th>Situação</th></tr></thead><tbody>';
    for (const n of snap.nodes) {
      const ok = n.validity === "current_within_scope";
      const cls = ok ? "pill-ok" : "pill-warn";
      const lbl = ok ? "em uso" : "suspenso";
      const name = n.record_type === "source"
        ? `<button class="link" onclick="selectSourceForRect('${esc(n.id)}', ${Number(n.revision)})">${esc(n.title)}</button>` : esc(n.title);
      h += `<tr class="${ok ? "" : "withdrawn"}">
        <td><strong title="${esc(n.id)}">${name}</strong><div class="sub">${esc(n.summary)}</div></td>
        <td>${esc(n.revision)}</td>
        <td><span class="pill ${cls}">${lbl}</span></td>
      </tr>`;
    }
    h += "</tbody></table>";
    document.getElementById("nodes-container").innerHTML = h;
  }

  if (!snap.receipts.length) {
    document.getElementById("receipts-container").innerHTML = '<p class="sub">Nenhum ainda.</p>';
  } else {
    let rh = '<table><thead><tr><th>Comprovante</th><th>Situação</th></tr></thead><tbody>';
    for (const rc of snap.receipts) {
      const cls = rc.status === "verified" ? "pill-ok" : (rc.status === "stale" ? "pill-warn" : "pill-danger");
      const claimsTxt = (rc.claims || []).map(c => c.id).join(", ");
      rh += `<tr>
        <td><code>${esc(rc.receipt_id.slice(0, 10))}</code><div class="sub">${esc(claimsTxt || (rc.errors || []).join(", "))}</div></td>
        <td><span class="pill ${cls}">${esc({ verified: "válido", stale: "vencido", rejected: "recusado" }[rc.status] || rc.status)}</span></td>
      </tr>`;
    }
    rh += "</tbody></table>";
    document.getElementById("receipts-container").innerHTML = rh;
  }
}

async function loadScenario(id) {
  currentScenario = id;
  document.getElementById("active-scenario-label").textContent = "Caso carregado: " + ({ engenharia_cotacao: "cotação de GPU", juridico_contrato: "contrato e aditivos", pesquisa_decisao: "pesquisa com avaliação" }[id] || id);
  const res = await api("/api/scenario/load", "POST", { scenario_id: id });
  report("Caso carregado. Agora mude a premissa e veja o que sai de uso.", res);
  await refreshAll();
}

async function simulateMutation() {
  const res = await api("/api/scenario/mutate", "POST", { scenario_id: currentScenario });
  report(suspendedText(res.mutation), res);
  await refreshAll();
}

async function testAttributionFirewall() {
  const res = await api("/api/test-attribution-firewall", "POST", {});
  report(res.firewall_triggered
    ? `Gravação recusada: a frase é de ${res.quote_owner_in_source} e foi atribuída a ${res.attempted_subject}.`
    : "A atribuição errada passou. Isso é um defeito.", res, true);
  await refreshAll();
}

async function runSearch() {
  const q = document.getElementById("q-input").value.trim();
  if (!q) return;
  const res = await api("/api/search", "POST", { query: q, limit: 8 });
  if (!res.results || !res.results.length) {
    document.getElementById("search-box").textContent = `Nada em uso com esse termo. Suspensos fora do resultado: ${res.excluded_stale ?? 0}.`;
    return;
  }
  let h = `<div class="sub">Suspensos fora do resultado: ${esc(res.excluded_stale)}</div><table><tbody>`;
  for (const r of res.results) {
    h += `<tr><td><strong>${esc(r.title)}</strong></td><td>revisão ${esc(r.revision)}</td></tr>`;
  }
  h += "</tbody></table>";
  document.getElementById("search-box").innerHTML = h;
}

async function submitSource() {
  const key = document.getElementById("src-key").value.trim() || ("src-" + Date.now());
  const title = document.getElementById("src-title").value.trim();
  const kind = document.getElementById("src-kind").value;
  const content = document.getElementById("src-content").value;
  const res = await api("/api/source/create", "POST", { key, title, source_kind: kind, content });
  report("Fonte registrada.", res);
  await refreshAll();
}

async function submitRectification() {
  const record_id = document.getElementById("rect-id").value.trim();
  const expected_revision = Number(document.getElementById("rect-rev").value);
  const reason = document.getElementById("rect-reason").value.trim();
  const content = document.getElementById("rect-content").value;
  const key = "rect-" + Date.now();
  const res = await api("/api/source/rectify", "POST", { key, record_id, expected_revision, reason, content });
  report(suspendedText(res), res);
  await refreshAll();
}

window.onload = refreshAll;
</script>
</body>
</html>
"""


def _allowed_host(host: str) -> bool:
    match = _ALLOWED_HOST_RE.fullmatch((host or "").strip())
    if not match:
        return False
    port_s = match.group(1)
    return port_s is None or 1 <= int(port_s) <= 65535


def create_studio_server(
    workspace: "DossieWorkspace",
    host: str = "127.0.0.1",
    port: int = 8090,
    *,
    rate_limit_requests: int = DEFAULT_RATE_LIMIT_REQUESTS,
    rate_limit_window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Por segurança, o Dossier Studio vincula exclusivamente em interface de loopback local.")

    csrf_token = secrets.token_hex(24)
    lock = threading.RLock()
    rate_limiter = RateLimiter(
        max_requests=rate_limit_requests,
        window_seconds=rate_limit_window_seconds,
    )

    class StudioHandler(BaseHTTPRequestHandler):
        def _init_request_tracking(self) -> None:
            self._body_consumed = False

        def _drain_unconsumed_body(self) -> None:
            """Drena corpos pequenos/moderados antes de fechar em erro >= 400 (evita TCP RST no Windows)."""
            if getattr(self, "_body_consumed", False):
                return
            self._body_consumed = True
            if self.command in ("GET", "HEAD"):
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                return
            if length <= 0 or length > _MAX_DRAIN_BYTES:
                return
            prev_timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(0.5)
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, _DRAIN_CHUNK_BYTES))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except OSError:
                pass
            finally:
                try:
                    self.connection.settimeout(prev_timeout)
                except OSError:
                    pass

        def _verify_host(self) -> bool:
            if not _allowed_host(self.headers.get("Host", "")):
                self._send_json({"status": "denied", "reason": "Host HTTP não autorizado"}, code=403)
                return False
            return True

        def _check_rate_limit(self) -> bool:
            client_key = self.client_address[0] if self.client_address else "local"
            allowed, _, retry_after = rate_limiter.allow(client_key)
            if not allowed:
                retry_seconds = max(1, math.ceil(retry_after))
                self._send_json(
                    {
                        "status": "rate_limited",
                        "error": "rate_limit_exceeded",
                        "retry_after_seconds": retry_seconds,
                        "reason": "Limite temporário de requisições excedido; aguarde antes de tentar novamente.",
                    },
                    code=429,
                    extra_headers={
                        "Retry-After": str(retry_seconds),
                        "X-RateLimit-Limit": str(rate_limiter.max_requests),
                        "X-RateLimit-Remaining": "0",
                    },
                )
                return False
            return True

        def _verify_csrf(self) -> bool:
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site and sec_site not in ("same-origin", "none"):
                self._send_json({"status": "denied", "reason": "Requisição cross-site bloqueada"}, code=403)
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed = urllib.parse.urlparse(origin)
                if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
                    self._send_json({"status": "denied", "reason": "Origem não autorizada"}, code=403)
                    return False
            supplied = self.headers.get("X-Dossie-Token") or ""
            if not supplied or not secrets.compare_digest(supplied, csrf_token):
                self._send_json({"status": "denied", "reason": "Token de sessão inválido"}, code=403)
                return False
            return True

        def _read_body(self) -> dict | None:
            if self.headers.get("Transfer-Encoding"):
                self._body_consumed = True
                self._send_json({"status": "invalid", "reason": "Transfer-Encoding não suportado"}, code=411)
                return None
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                self._body_consumed = True
                self._send_json({"status": "invalid", "reason": "Content-Length inválido"}, code=400)
                return None
            if length < 0:
                self._body_consumed = True
                self._send_json({"status": "invalid", "reason": "Content-Length negativo"}, code=400)
                return None
            if length > MAX_BODY_BYTES:
                self._drain_unconsumed_body()
                self._send_json({"status": "invalid", "reason": "Corpo excede 64 KB"}, code=413)
                return None
            self._body_consumed = True
            if length == 0:
                return {}
            try:
                obj = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._send_json({"status": "invalid", "reason": "JSON inválido"}, code=400)
                return None
            if not isinstance(obj, dict):
                self._send_json({"status": "invalid", "reason": "Objeto JSON esperado"}, code=400)
                return None
            return obj

        def do_GET(self):
            self._init_request_tracking()
            if not self._verify_host() or not self._check_rate_limit():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                body = STUDIO_HTML.replace("__STUDIO_CSRF_TOKEN__", csrf_token).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
                self.end_headers()
                try:
                    self.wfile.write(body)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True
            elif parsed.path == "/api/scenarios":
                self._send_json({"status": "ok", "scenarios": list(SCENARIO_CATALOG.values())})
            elif parsed.path == "/api/snapshot":
                with lock:
                    self._send_json(workspace.snapshot())
            else:
                self._send_json({"status": "not_found", "reason": "Rota inexistente"}, code=404)

        def do_POST(self):
            self._init_request_tracking()
            if not self._verify_host() or not self._check_rate_limit() or not self._verify_csrf():
                return
            data = self._read_body()
            if data is None:
                return
            parsed = urllib.parse.urlparse(self.path)
            from nucleo import Conflict, Invalid, Locked, Uncertain

            try:
                with lock:
                    if parsed.path == "/api/scenario/load":
                        sid = str(data.get("scenario_id", "engenharia_cotacao"))
                        res = load_scenario(workspace, sid)
                        self._send_json({"status": "ok", "loaded": res})
                    elif parsed.path == "/api/scenario/mutate":
                        sid = str(data.get("scenario_id", "engenharia_cotacao"))
                        res = simulate_premise_change(workspace, sid)
                        self._send_json({"status": "ok", "mutation": res})
                    elif parsed.path == "/api/source/create":
                        res = workspace.ingest_source(
                            str(data.get("key", "")),
                            str(data.get("title", "")),
                            str(data.get("content", "")),
                            source_kind=str(data.get("source_kind", "document")),
                        )
                        self._send_json(res)
                    elif parsed.path == "/api/source/rectify":
                        res = workspace.rectify_source(
                            str(data.get("key", "")),
                            str(data.get("record_id", "")),
                            int(data.get("expected_revision", 1)),
                            str(data.get("content", "")),
                            str(data.get("reason", "")),
                        )
                        self._send_json({"status": "ok", **res})
                    elif parsed.path == "/api/search":
                        res = workspace.search(str(data.get("query", "")), limit=int(data.get("limit", 10)))
                        self._send_json({"status": "ok", **res})
                    elif parsed.path == "/api/test-attribution-firewall":
                        self._send_json(_run_attribution_demo(workspace))
                    else:
                        self._send_json({"status": "not_found", "reason": "Endpoint inexistente"}, code=404)
            except (Invalid, Conflict, Uncertain, Locked, ValueError, KeyError) as exc:
                self._send_json({"status": "rejected", "error_type": type(exc).__name__, "reason": str(exc)}, code=422)

        def _send_json(self, payload: dict, code: int = 200, *, extra_headers: dict[str, str] | None = None):
            if code >= 400:
                self._drain_unconsumed_body()
                self.close_connection = True
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for header_name, header_val in extra_headers.items():
                    self.send_header(header_name, header_val)
            if code >= 400:
                self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(raw)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer((host, port), StudioHandler)
    server.csrf_token = csrf_token  # type: ignore[attr-defined]
    server.rate_limiter = rate_limiter  # type: ignore[attr-defined]
    return server


def _run_attribution_demo(ws: "DossieWorkspace") -> dict:
    """Demonstra ao vivo o bloqueio determinístico de falsa atribuição entre duas pessoas."""
    from atribuicao import AttributionError

    ata = ws.ingest_source(
        "demo-attr-ata",
        "Ata de Teste de Atribuição Estrita",
        "Lívia Rocha aprovou a janela técnica de 45ms. Bruno Tavares definiu o teto emergencial de 190000 reais.",
        source_kind="conversation",
    )
    ref_ata = {"record_id": ata["id"], "revision": ata["revision"]}
    livia = ws.register_person("demo-attr-livia", "Lívia Rocha", ref_ata, aliases=["Lívia"])
    ws.register_person("demo-attr-bruno", "Bruno Tavares", ref_ata, aliases=["Bruno"])
    try:
        ws.register_assertion(
            "demo-attr-ataque-" + os.urandom(4).hex(),
            "Tentativa inválida de atribuir fala de Bruno a Lívia",
            subject_ref={"record_id": livia["id"], "revision": livia["revision"]},
            predicate="reports_value",
            nature="third_party_report",
            asserted_by="simulador_adversarial",
            refs_list=[ref_ata],
            value={"type": "number", "content": 190000},
            evidence_quote="Bruno Tavares definiu o teto emergencial de 190000 reais.",
            evidence_source=ref_ata,
        )
    except AttributionError as blocked:
        return {
            "firewall_triggered": True,
            "verdict": "BLOCKED_BY_ATTRIBUTION_FIREWALL",
            "attempted_subject": "Lívia Rocha",
            "quote_owner_in_source": "Bruno Tavares",
            "engine_reason": str(blocked),
        }
    return {"firewall_triggered": False, "verdict": "UNEXPECTED_PASS"}
