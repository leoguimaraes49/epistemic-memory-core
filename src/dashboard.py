#!/usr/bin/env python3
"""
Dashboard Web Local para o Epistemic Memory Core
Interface interativa de visualização, busca e operação do sistema.
Utiliza apenas a biblioteca padrão do Python (sem dependências externas).
"""
from collections import deque
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import ponte_pessoal as p

MAX_POST_BYTES = 65536
DEFAULT_RATE_LIMIT_REQUESTS = 300
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
_MAX_DRAIN_BYTES = 262144
_DRAIN_CHUNK_BYTES = 16384
SESSION_TOKEN = secrets.token_hex(24)
_ALLOWED_HOST_RE = re.compile(r'^(?:127\.0\.0\.1|localhost|\[::1\])(?::([1-9]\d{0,4}))?$', re.I)


class RateLimiter:
    """Limitador de taxa em janela deslizante thread-safe usando apenas stdlib."""

    def __init__(self, max_requests=DEFAULT_RATE_LIMIT_REQUESTS, window_seconds=DEFAULT_RATE_LIMIT_WINDOW_SECONDS):
        if type(max_requests) is not int or max_requests < 1:
            raise ValueError('max_requests deve ser inteiro positivo')
        if not isinstance(window_seconds, (int, float)) or isinstance(window_seconds, bool) or not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError('window_seconds deve ser número finito positivo')
        self.max_requests = max_requests
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._buckets = {}

    def allow(self, key='default'):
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

    def reset(self):
        with self._lock:
            self._buckets.clear()

HTML_PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Painel · Epistemic Memory Core</title>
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
  .container { max-width: 1080px; margin: 0 auto; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: end; gap: 16px; margin-bottom: 22px; }
  .sub { font-size: 0.9rem; color: var(--soft); }
  .badge { font-size: 0.9rem; font-weight: 600; color: var(--soft); }
  .badge-success { color: var(--blue); }
  .badge-warning { color: var(--red); }
  .facts { display: flex; flex-wrap: wrap; gap: 14px 48px; padding: 14px 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); margin-bottom: 20px; }
  .facts dt { font-size: 0.88rem; color: var(--soft); }
  .facts dd { font-size: 1.35rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .facts .sub { font-size: 0.82rem; }
  .tabs { display: flex; flex-wrap: wrap; gap: 4px 22px; margin-bottom: 22px; }
  .tab-btn { background: none; border: 0; border-bottom: 2px solid transparent; border-radius: 0; color: var(--soft); padding: 6px 0; }
  .tab-btn:hover { color: var(--ink); }
  .tab-btn.active { color: var(--ink); border-bottom-color: var(--blue); }
  .tab-content { display: none; }
  .tab-content.active { display: block; }
  .tab-content h2 { margin-bottom: 12px; }
  .search-box { display: flex; gap: 8px; margin: 12px 0; max-width: 640px; }
  .search-box input { margin: 0; }
  .task { display: flex; justify-content: space-between; align-items: center; gap: 24px; padding: 12px 0; border-bottom: 1px solid var(--rule); }
  .task button { flex: none; }
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>Epistemic Memory Core</h1>
      <p class="sub">Painel do cofre local. <span id="version-badge"></span></p>
    </div>
    <button class="sec" onclick="loadAll()">Atualizar</button>
  </header>

  <dl class="facts">
    <div><dt>Registros</dt><dd id="records-count">–</dd><span class="sub" id="flow-status">Verificando…</span></div>
    <div><dt>Tarefas em segundo plano</dt><dd id="worker-status">–</dd><span class="sub" id="worker-heartbeat">Verificando…</span></div>
    <div><dt>Pendências</dt><dd id="demands-count">–</dd><span class="sub" id="demands-waiting"></span></div>
    <div><dt>Testes locais</dt><dd id="test-status">–</dd><span class="sub" id="test-detail">Verificando…</span></div>
  </dl>

  <nav class="tabs">
    <button class="tab-btn active" onclick="switchTab('tab-busca')">Buscar</button>
    <button class="tab-btn" onclick="switchTab('tab-demandas')">Pendências</button>
    <button class="tab-btn" onclick="switchTab('tab-fontes')">Fontes</button>
    <button class="tab-btn" onclick="switchTab('tab-operacoes')">Manutenção</button>
    <button class="tab-btn" onclick="switchTab('tab-manual')">Manual</button>
  </nav>

  <section id="tab-busca" class="tab-content active">
    <h2>Buscar no cofre</h2>
    <p class="sub" id="embedding-status">Verificando a busca por vetores…</p>
    <div class="search-box">
      <input type="text" id="search-input" aria-label="Buscar" placeholder="Termo ou pergunta" onkeydown="if(event.key==='Enter') executeSearch()">
      <button onclick="executeSearch()">Buscar</button>
    </div>
    <div id="search-results" class="sub">O que está suspenso não aparece na busca.</div>
  </section>

  <section id="tab-demandas" class="tab-content">
    <h2>Pendências</h2>
    <div id="demands-table-container" class="sub">Carregando…</div>
  </section>

  <section id="tab-fontes" class="tab-content">
    <h2>Fontes</h2>
    <div id="sources-table-container" class="sub">Carregando…</div>
  </section>

  <section id="tab-operacoes" class="tab-content">
    <h2>Manutenção</h2>
    <div class="task">
      <div><h3>Conferir os arquivos</h3><p class="sub">Compara cada nota com o hash gravado e aponta edições feitas por fora.</p></div>
      <button class="sec" onclick="triggerTask('audit_vault')">Conferir</button>
    </div>
    <div class="task">
      <div><h3>Refazer as páginas de resumo</h3><p class="sub">Reconstrói os índices em 80_Visoes.</p></div>
      <button class="sec" onclick="triggerTask('refresh_view')">Refazer</button>
    </div>
    <div class="task">
      <div><h3>Rodar os testes locais</h3><p class="sub">Usa dados fictícios. Precisa das tarefas em segundo plano ativas.</p></div>
      <button class="sec" onclick="triggerTask('selftest')">Rodar</button>
    </div>
    <pre id="op-log" style="margin-top:18px">O resultado de cada ação aparece aqui.</pre>
  </section>

  <section id="tab-manual" class="tab-content">
    <h2>Manual</h2>
    <p class="sub">Os 17 capítulos ficam em 00_Manual. Os mais consultados:</p>
    <table>
      <tbody>
        <tr><td>01</td><td>Fundamentos</td><td class="sub">Diferença entre evidência e conclusão; identificadores que não mudam.</td></tr>
        <tr><td>05</td><td>Memória de busca</td><td class="sub">Texto, vetores locais e a fusão dos dois resultados.</td></tr>
        <tr><td>12</td><td>Execução verificada</td><td class="sub">Gravação em duas fases e travas do sistema operacional.</td></tr>
        <tr><td>15</td><td>Garantias de execução</td><td class="sub">Reserva de nomes, leitura só do que foi confirmado e comprovantes.</td></tr>
        <tr><td>16</td><td>Retomada e supervisão</td><td class="sub">O que acontece com tarefas interrompidas.</td></tr>
        <tr><td>17</td><td>Atribuição e continuações</td><td class="sub">Quem disse o quê, com a citação exata.</td></tr>
      </tbody>
    </table>
  </section>
</div>

    <script>
        function escapeHTML(value) {
            const element = document.createElement('span');
            element.textContent = String(value ?? '');
            return element.innerHTML;
        }

        function switchTab(tabId) {
            document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
            document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
            event.target.classList.add('active');
            document.getElementById(tabId).classList.add('active');
        }

        const EMC_CSRF_TOKEN = "__EMC_CSRF_TOKEN__";

        async function fetchAPI(endpoint, options = {}) {
            try {
                const reqOptions = { ...options };
                const method = (reqOptions.method || 'GET').toUpperCase();
                if (method !== 'GET' && method !== 'HEAD') {
                    reqOptions.headers = {
                        ...(reqOptions.headers || {}),
                        'X-EMC-Token': EMC_CSRF_TOKEN
                    };
                }
                const res = await fetch(endpoint, reqOptions);
                return await res.json();
            } catch (err) {
                console.error("Erro na API:", err);
                return { status: "error", error: err.toString() };
            }
        }

        async function loadAll() {
            // Estado Geral
            const estado = await fetchAPI('/api/estado');
            if (estado.status === 'ok') {
                document.getElementById('version-badge').textContent = 'Versão ' + estado.version + '.';
            }

            // Configuração e último resultado dos testes (não executa testes).
            const diagnostic = await fetchAPI('/api/diagnostico');
            const testStatus = document.getElementById('test-status');
            const testDetail = document.getElementById('test-detail');
            const embedStatus = document.getElementById('embedding-status');
            if (diagnostic.status === 'ok') {
                const t = diagnostic.tests;
                const labels = {passed: 'Aprovados', failed: 'Falharam', incomplete: 'Incompletos',
                    changed_during_test: 'Código mudou', stale: 'Vencidos', not_run: 'Não rodaram'};
                testStatus.textContent = labels[t.status] || 'Sem informação';
                testDetail.textContent = t.suites == null ? 'nenhum resultado para este código' :
                    t.passed + '/' + t.suites + ' suítes' + (t.checked_at ? ', ' + t.checked_at : '');
                embedStatus.textContent = diagnostic.embeddings_enabled ?
                    'Busca por texto, ligações e vetores, se o modelo estiver instalado.' : 'Busca por texto e ligações.';
            } else {
                testStatus.textContent = 'Sem informação';
                testDetail.textContent = 'não foi possível consultar';
                embedStatus.textContent = '';
            }

            // Executor & Worker
            const executor = await fetchAPI('/api/executor');
            if (executor.worker) {
                const w = executor.worker;
                const workerLabels = {not_started: 'Não iniciadas', stopped: 'Paradas',
                    not_running: 'Paradas', stale: 'Sem resposta', running: 'Ativas'};
                document.getElementById('worker-status').textContent = workerLabels[w.health] || 'Sem informação';
                document.getElementById('worker-heartbeat').textContent = w.heartbeat_age_seconds != null ? 'última resposta há ' + Number(w.heartbeat_age_seconds).toFixed(1) + ' s' : '';
            }

            // Fluxo
            const fluxo = await fetchAPI('/api/fluxo');
            if (fluxo.status === 'ok') {
                document.getElementById('records-count').textContent = fluxo.records ?? '–';
                document.getElementById('flow-status').textContent = fluxo.issues && fluxo.issues.length ? 
                    fluxo.issues.length + ' problemas de referência' : 'referências íntegras';
            } else if (fluxo.reason) {
                document.getElementById('records-count').textContent = '–';
                document.getElementById('flow-status').textContent = fluxo.reason;
            }

            // Demandas
            loadDemandas();
            loadFontes();
        }

        async function loadDemandas() {
            const data = await fetchAPI('/api/demandas');
            if (data && data.status === 'denied') {
                document.getElementById('demands-count').textContent = '–';
                document.getElementById('demands-waiting').textContent = 'acesso bloqueado';
                document.getElementById('demands-table-container').textContent = data.reason || 'Acesso desabilitado.';
                return;
            }
            if (data && data.demands) {
                document.getElementById('demands-count').textContent = data.demands.length;
                const waiting = data.demands.filter(d => d.operational_status === 'waiting_user' || d.operational_status === 'expired_needs_review').length;
                document.getElementById('demands-waiting').textContent = waiting + ' esperando resposta';

                let html = '<table><thead><tr><th>Pedido</th><th>Situação</th><th>Pergunta ou erro</th></tr></thead><tbody>';
                data.demands.forEach(d => {
                    const badgeClass = d.operational_status === 'completed' ? 'badge-success' : 'badge-warning';
                    html += `<tr>
                        <td title="${escapeHTML(d.id)}">${escapeHTML(d.request_key)}</td>
                        <td><span class="badge ${badgeClass}">${escapeHTML(d.operational_status)}</span></td>
                        <td>${d.question ? '<strong>' + escapeHTML(d.question) + '</strong>' : escapeHTML(d.error || '')}</td>
                    </tr>`;
                });
                html += '</tbody></table>';
                document.getElementById('demands-table-container').innerHTML = html;
            }
        }

        async function loadFontes() {
            const data = await fetchAPI('/api/fontes');
            if (data && data.status === 'denied') {
                document.getElementById('sources-table-container').textContent = data.reason || 'Acesso desabilitado.';
                return;
            }
            if (data && data.records) {
                let html = '<table><thead><tr><th>Fonte</th><th>Revisão</th></tr></thead><tbody>';
                data.records.slice(0, 15).forEach(f => {
                    html += `<tr>
                        <td title="${escapeHTML(f.id)}">${escapeHTML(f.title)}</td>
                        <td>${escapeHTML(f.revision)}</td>
                    </tr>`;
                });
                html += '</tbody></table>';
                document.getElementById('sources-table-container').innerHTML = html;
            }
        }

        async function executeSearch() {
            const query = document.getElementById('search-input').value.trim();
            if (!query) return;
            const container = document.getElementById('search-results');
            container.textContent = 'Buscando…';

            const res = await fetchAPI('/api/buscar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ consulta: query, limite: 8 })
            });

            if (res.status && res.status !== 'ok') {
                container.textContent = 'Busca indisponível: ' + (res.reason || res.error || res.message || JSON.stringify(res));
            } else if (res.results && res.results.length) {
                let html = '<table><thead><tr><th>Registro</th><th>Trecho</th></tr></thead><tbody>';
                res.results.forEach(r => {
                    html += `<tr>
                        <td><strong>${escapeHTML(r.title || r.id)}</strong></td>
                        <td>${escapeHTML(r.snippet || (r.text ? r.text.substring(0, 140) + '…' : ''))}</td>
                    </tr>`;
                });
                html += '</tbody></table>';
                container.innerHTML = html;
            } else {
                container.textContent = 'Nada encontrado com esse termo.';
            }
        }

        async function triggerTask(tipo) {
            const opLog = document.getElementById('op-log');
            opLog.textContent = 'Enviando…';
            const res = await fetchAPI('/api/manutencao', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tipo: tipo })
            });
            opLog.textContent = JSON.stringify(res, null, 2);
            setTimeout(loadAll, 1000);
        }

        window.onload = loadAll;
    </script>
</body>
</html>
"""

def dashboard_diagnostic():
    """Consulta configuração e resultado anterior, sem iniciar os autotestes."""
    execution = p.estado_execucao()
    if execution.get('status') != 'ok':
        return execution
    from autoteste import REAL_SYSTEM, fingerprint
    report_path = REAL_SYSTEM / 'estado' / 'autoteste.json'
    tests = {'status': 'not_run', 'suites': None, 'passed': None}
    try:
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding='utf-8'))
            suites = report.get('suites', [])
            tests = {'status': report.get('status', 'unknown'), 'suites': len(suites),
                     'passed': sum(s.get('status') == 'passed' for s in suites),
                     'checked_at': report.get('checked_at')}
            if report.get('fingerprint') != fingerprint():
                tests['status'] = 'stale'
    except (OSError, ValueError, TypeError, AttributeError):
        tests = {'status': 'unknown', 'suites': None, 'passed': None}
    return {'status': 'ok', 'tests': tests,
            'embeddings_enabled': bool(execution.get('enabled') and execution.get('embeddings_enabled'))}


def _is_allowed_host(host_header):
    if not isinstance(host_header, str):
        return False
    match = _ALLOWED_HOST_RE.fullmatch(host_header.strip())
    if not match:
        return False
    port_str = match.group(1)
    return port_str is None or 1 <= int(port_str) <= 65535


class DashboardHandler(BaseHTTPRequestHandler):
    csrf_token = SESSION_TOKEN
    _server_limiter_lock = threading.Lock()

    def _init_request_tracking(self):
        self._body_consumed = False

    def _get_rate_limiter(self):
        limiter = getattr(self.server, 'rate_limiter', None)
        if limiter is None:
            with self._server_limiter_lock:
                limiter = getattr(self.server, 'rate_limiter', None)
                if limiter is None:
                    limiter = RateLimiter()
                    self.server.rate_limiter = limiter
        return limiter

    def _check_rate_limit(self):
        limiter = self._get_rate_limiter()
        client_key = self.client_address[0] if self.client_address else 'local'
        allowed, _, retry_after = limiter.allow(client_key)
        if not allowed:
            retry_seconds = max(1, math.ceil(retry_after))
            self.send_json(
                {
                    'status': 'rate_limited',
                    'error': 'rate_limit_exceeded',
                    'retry_after_seconds': retry_seconds,
                    'reason': 'Limite temporário de requisições excedido; aguarde antes de tentar novamente.',
                },
                code=429,
                extra_headers={
                    'Retry-After': str(retry_seconds),
                    'X-RateLimit-Limit': str(limiter.max_requests),
                    'X-RateLimit-Remaining': '0',
                },
            )
            return False
        return True

    def _drain_unconsumed_body(self):
        """Drena corpos pequenos/moderados antes de fechar em erro >= 400 (evita TCP RST no Windows)."""
        if getattr(self, '_body_consumed', False):
            return
        self._body_consumed = True
        if self.command in ('GET', 'HEAD'):
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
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

    def _check_host(self):
        if not _is_allowed_host(self.headers.get('Host', '')):
            self.send_json({'status': 'denied', 'reason': 'Host HTTP não autorizado'}, code=403)
            return False
        return True

    def _check_csrf(self):
        sec_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
        if sec_site and sec_site not in ('same-origin', 'none'):
            self.send_json({'status': 'denied', 'reason': 'Requisição cross-site bloqueada'}, code=403)
            return False
        origin = (self.headers.get('Origin') or '').strip()
        if origin:
            parsed = urllib.parse.urlparse(origin)
            if parsed.scheme not in ('http', 'https') or (parsed.hostname or '').lower() not in ('127.0.0.1', 'localhost', '::1'):
                self.send_json({'status': 'denied', 'reason': 'Origem HTTP não autorizada'}, code=403)
                return False
        supplied = self.headers.get('X-EMC-Token') or ''
        if not supplied or not secrets.compare_digest(supplied, self.csrf_token):
            self.send_json({'status': 'denied', 'reason': 'Token de sessão ausente ou inválido'}, code=403)
            return False
        return True

    def _read_json_body(self):
        if self.headers.get('Transfer-Encoding'):
            self._body_consumed = True
            self.send_json({'status': 'invalid', 'reason': 'Transfer-Encoding não suportado'}, code=411)
            return None
        raw_len = self.headers.get('Content-Length', '0')
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            self._body_consumed = True
            self.send_json({'status': 'invalid', 'reason': 'Content-Length inválido'}, code=400)
            return None
        if length < 0:
            self._body_consumed = True
            self.send_json({'status': 'invalid', 'reason': 'Content-Length negativo'}, code=400)
            return None
        if length > MAX_POST_BYTES:
            self._drain_unconsumed_body()
            self.send_json({'status': 'invalid', 'reason': 'Corpo excede limite de 64 KB'}, code=413)
            return None
        self._body_consumed = True
        if length == 0:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            self.send_json({'status': 'invalid', 'reason': 'Corpo JSON inválido'}, code=400)
            return None
        if not isinstance(payload, dict):
            self.send_json({'status': 'invalid', 'reason': 'Objeto JSON esperado'}, code=400)
            return None
        return payload

    def do_GET(self):
        self._init_request_tracking()
        if not self._check_host() or not self._check_rate_limit():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path in ('/', '/index.html'):
            rendered = HTML_PAGE.replace('__EMC_CSRF_TOKEN__', self.csrf_token).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(rendered)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            try:
                self.wfile.write(rendered)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
        elif url.path == '/api/estado':
            self.send_json(p.estado())
        elif url.path == '/api/diagnostico':
            self.send_json(dashboard_diagnostic())
        elif url.path == '/api/executor':
            self.send_json(p.estado_executor())
        elif url.path == '/api/fluxo':
            self.send_json(p.verificar_fluxo())
        elif url.path == '/api/demandas':
            self.send_json(p.listar_demandas(30))
        elif url.path == '/api/fontes':
            self.send_json(p.listar_fontes())
        else:
            self.send_json({'status': 'not_found', 'reason': 'Não encontrado'}, code=404)

    def do_POST(self):
        self._init_request_tracking()
        if not self._check_host() or not self._check_rate_limit() or not self._check_csrf():
            return
        data = self._read_json_body()
        if data is None:
            return
        url = urllib.parse.urlparse(self.path)
        if url.path == '/api/buscar':
            query = data.get('consulta', '')
            limite = data.get('limite', 10)
            self.send_json(p.buscar_contexto(query, limite=limite))
        elif url.path == '/api/manutencao':
            tipo = data.get('tipo', 'refresh_view')
            op_key = 'dash-' + os.urandom(8).hex()
            self.send_json(p.enfileirar_manutencao(op_key, tipo))
        elif url.path == '/api/autotestes':
            self.send_json(p.executar_autotestes())
        else:
            self.send_json({'status': 'not_found', 'reason': 'Endpoint não encontrado'}, code=404)

    def send_json(self, data, code=200, extra_headers=None):
        if code >= 400:
            self._drain_unconsumed_body()
            self.close_connection = True
        payload_bytes = json.dumps(data, indent=2, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload_bytes)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cache-Control', 'no-store')
        if extra_headers:
            for header_name, header_val in extra_headers.items():
                self.send_header(header_name, header_val)
        if code >= 400:
            self.send_header('Connection', 'close')
        self.end_headers()
        try:
            self.wfile.write(payload_bytes)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def log_message(self, format, *args):
        # Silencia logs de polling do dashboard no terminal
        return

def run_dashboard(port=8080, max_tries=20, rate_limit_requests=DEFAULT_RATE_LIMIT_REQUESTS, rate_limit_window_seconds=DEFAULT_RATE_LIMIT_WINDOW_SECONDS):
    limiter = RateLimiter(max_requests=rate_limit_requests, window_seconds=rate_limit_window_seconds)
    last_error = None
    for candidate_port in range(port, min(65536, port + max(1, max_tries))):
        server_address = ('127.0.0.1', candidate_port)
        try:
            httpd = ThreadingHTTPServer(server_address, DashboardHandler)
            httpd.rate_limiter = limiter
        except OSError as exc:
            last_error = exc
            continue
        try:
            print(f"Epistemic Memory Core dashboard: http://127.0.0.1:{candidate_port}")
            print("Pressione Ctrl+C para encerrar.")
            httpd.serve_forever()
            return
        finally:
            httpd.server_close()
    raise OSError(f"Nenhuma porta local disponível a partir de {port}") from last_error


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8080
    run_dashboard(port)


if __name__ == '__main__':
    main()
