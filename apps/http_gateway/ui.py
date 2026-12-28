"""Interface Web Interativa Zero-Dependência — SVG Knowledge Graph & Lineage Inspector.

Renderiza exclusivamente HTML5 + CSS + SVG + JavaScript nativo (100% stdlib, sem CDNs),
com escapamento estrito contra XSS em HTML/SVG e token de sessão injetado por bootstrap.
"""
from __future__ import annotations

import json

GATEWAY_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="icon" href="data:,">
<title>Mapa da memória · Epistemic Memory Core</title>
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
  .wrap { max-width: 1240px; margin: 0 auto; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: end; gap: 16px; margin-bottom: 22px; }
  .sub { font-size: 0.9rem; color: var(--soft); }
  .btn-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .badge { font-size: 0.86rem; font-weight: 600; color: var(--soft); }
  .badge-active { color: var(--blue); }
  .badge-suspended, .badge-danger { color: var(--red); }
  .facts { display: flex; flex-wrap: wrap; gap: 14px 44px; padding: 14px 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); margin-bottom: 20px; }
  .facts dt { font-size: 0.88rem; color: var(--soft); }
  .facts dd { font-size: 1.35rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .facts dd.mono { font-size: 1rem; line-height: 2rem; }
  .facts .sub { font-size: 0.82rem; }
  .toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px; margin-bottom: 14px; }
  .toolbar input { width: 240px; margin: 0; }
  button.sec.active-filter { border-color: var(--blue); color: var(--blue); }
  .workspace-grid { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 32px; margin-bottom: 30px; }
  @media (max-width: 1000px) { .workspace-grid { grid-template-columns: 1fr; } }
  .svg-stage { overflow: auto; border-top: 1px solid var(--ink); margin-top: 8px; }
  svg#lineage-svg { display: block; width: 100%; min-width: 820px; }
  svg#lineage-svg g[tabindex] { cursor: pointer; }
  .inspector-section { margin-top: 16px; }
  .inspector-section h3 { margin-bottom: 6px; }
  .kv-row { display: flex; justify-content: space-between; gap: 12px; font-size: 0.9rem; padding: 3px 0; }
  .hash-box { background: var(--wash); padding: 6px 9px; word-break: break-all; margin-top: 4px; }
  .list-item { border-bottom: 1px solid var(--rule); padding: 7px 0; font-size: 0.9rem; cursor: pointer; }
  .list-item:hover strong { text-decoration: underline; }
  .list-item.withdrawn strong { text-decoration: line-through; text-decoration-color: var(--red); text-decoration-thickness: 2px; }
  .diff-view { background: var(--wash); padding: 10px; max-height: 220px; overflow: auto; font-family: var(--mono); font-size: 0.8rem; white-space: pre-wrap; }
  .diff-add { color: var(--blue); }
  .diff-del { color: var(--red); text-decoration: line-through; }
  .diff-hdr { color: var(--soft); }
  details { border-top: 1px solid var(--rule); padding: 14px 0; }
  summary { font-family: var(--serif); font-weight: 700; font-size: 1.1rem; cursor: pointer; }
  details > :not(summary) { margin-top: 12px; }
  .auth-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .auth-bar input { width: 310px; max-width: 100%; margin: 0; }
  .console-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
  @media (max-width: 900px) { .console-grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Mapa da memória</h1>
      <p class="sub">Cada registro, de onde ele veio e o que deixa de valer quando a origem muda. <span class="badge" id="hdr-mode">Verificando…</span></p>
    </div>
    <div class="btn-row">
      <span class="badge" id="hdr-auth-scope">Somente leitura</span>
      <button class="sec" id="btn-seed" disabled title="Libere a escrita com o token do operador">Carregar exemplo</button>
      <button class="warn" id="btn-rectify-demo" disabled title="Libere a escrita com o token do operador">Corrigir a fonte</button>
      <button class="sec" id="btn-refresh">Atualizar</button>
    </div>
  </header>

  <dl class="facts">
    <div><dt>Em uso</dt><dd id="kpi-active">–</dd><span class="sub" id="kpi-total"></span></div>
    <div><dt>Suspensos</dt><dd style="color:var(--red)" id="kpi-suspended">–</dd><span class="sub">apoiados em revisão antiga</span></div>
    <div><dt>Revisões antigas</dt><dd id="kpi-superseded">–</dd><span class="sub">guardadas no histórico</span></div>
    <div><dt>Comprovantes</dt><dd id="kpi-receipts">–</dd><span class="sub" id="kpi-receipts-detail"></span></div>
    <div><dt>Estado do cofre</dt><dd class="mono" id="kpi-gen">–</dd><span class="sub" id="kpi-issues">Verificando…</span></div>
  </dl>

  <div class="toolbar">
    <div class="btn-row" id="status-filters">
      <button class="sec active-filter" data-filter="all">Todos</button>
      <button class="sec" data-filter="active">Em uso</button>
      <button class="sec" data-filter="suspended">Suspensos</button>
      <button class="sec" data-filter="superseded">Revisões antigas</button>
    </div>
    <div class="btn-row">
      <input id="quick-search-input" aria-label="Buscar registros" placeholder="Buscar registros">
      <button id="btn-quick-search">Buscar</button>
      <button class="sec" id="btn-clear-selection">Limpar seleção</button>
    </div>
  </div>

  <div class="workspace-grid">
    <section>
      <p class="sub" id="graph-hint">Escolha um registro para ver o que o sustenta e o que depende dele.</p>
      <div class="svg-stage">
        <svg id="lineage-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 300"></svg>
      </div>
    </section>
    <section id="inspector-card">
      <span class="badge" id="insp-status-badge">Nenhum registro escolhido</span>
      <div id="inspector-body"></div>
    </section>
  </div>

  <details id="auth-details">
    <summary>Liberar escrita (token do operador)</summary>
    <p class="sub">A página abre só para leitura. O token fica na memória desta aba e nunca é salvo.</p>
    <div class="auth-bar">
      <input type="password" id="operator-write-token" class="mono" aria-label="Token do operador" autocomplete="off" spellcheck="false" placeholder="Token do operador">
      <button id="btn-unlock-write" type="button">Liberar escrita</button>
      <button class="sec" id="btn-lock-write" type="button" style="display:none">Voltar para leitura</button>
    </div>
  </details>

  <details>
    <summary>Testar a API</summary>
    <div class="console-grid">
      <div>
        <select id="rest-preset" aria-label="Exemplo de requisição">
          <option value="health">GET /api/v1/health</option>
          <option value="graph">GET /api/v1/graph?include_superseded=true</option>
          <option value="lineage">GET /api/v1/lineage/&lt;record_id&gt;</option>
          <option value="post_source">POST /api/v1/sources</option>
          <option value="rectify_source">POST /api/v1/sources/rectify</option>
          <option value="post_knowledge">POST /api/v1/knowledge</option>
          <option value="verify_claims">POST /api/v1/verify-claims</option>
          <option value="search">POST /api/v1/search</option>
        </select>
        <div style="display:grid;grid-template-columns:110px 1fr;gap:8px">
          <select id="rest-method" aria-label="Método">
            <option value="GET">GET</option>
            <option value="POST">POST</option>
          </select>
          <input id="rest-path" aria-label="Caminho" value="/api/v1/health" class="mono">
        </div>
        <input id="rest-token-override" aria-label="Outro token" placeholder="Outro token (opcional)" class="mono">
        <textarea id="rest-body" rows="8" aria-label="Corpo JSON" placeholder="Corpo JSON"></textarea>
        <button id="btn-send-rest">Enviar</button>
      </div>
      <div>
        <span class="badge" id="rest-status-pill">Resposta</span>
        <pre class="json-out" id="rest-output">Escolha um exemplo e envie.</pre>
      </div>
    </div>
  </details>
</div>

<script>
(() => {
const GW_UI_TOKEN = __GW_UI_TOKEN_JSON__;
const SVG_NS = "http://www.w3.org/2000/svg";

// Mantido exclusivamente em memória de closure JS; nunca persistido em disco/storage.
let operatorWriteToken = "";
let currentAuthScope = "read_only";
let graphState = { nodes: [], edges: [], superseded_revisions: [], receipts: [] };
let activeFilter = "all";
let selectedNodeId = null;
let selectedLineage = null;

function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function updateWriteControlsUi() {
  const scopeBadge = document.getElementById("hdr-auth-scope");
  const seedBtn = document.getElementById("btn-seed");
  const rectBtn = document.getElementById("btn-rectify-demo");
  const lockBtn = document.getElementById("btn-lock-write");
  const isRw = currentAuthScope === "read_write" && Boolean(operatorWriteToken);
  if (isRw) {
    scopeBadge.className = "badge badge-active";
    scopeBadge.textContent = "Escrita liberada";
    seedBtn.disabled = false;
    rectBtn.disabled = false;
    seedBtn.title = "Grava um exemplo com cotação, ata e parecer";
    rectBtn.title = "Troca a primeira fonte por uma nova revisão";
    lockBtn.style.display = "inline-block";
  } else {
    scopeBadge.className = "badge";
    scopeBadge.textContent = "Somente leitura";
    seedBtn.disabled = true;
    rectBtn.disabled = true;
    seedBtn.title = "Libere a escrita com o token do operador";
    rectBtn.title = "Libere a escrita com o token do operador";
    lockBtn.style.display = "none";
  }
}

function getBearerToken(explicitToken = null) {
  if (explicitToken) return explicitToken;
  const custom = document.getElementById("rest-token-override").value.trim();
  if (custom) return custom;
  if (operatorWriteToken) return operatorWriteToken;
  return GW_UI_TOKEN;
}

async function gwFetch(path, method = "GET", bodyObj = null, explicitToken = null) {
  const t0 = performance.now();
  const headers = {
    "Authorization": "Bearer " + getBearerToken(explicitToken),
    "Accept": "application/json"
  };
  const opts = { method, headers };
  if (method !== "GET" && method !== "HEAD") {
    headers["Content-Type"] = "application/json";
    opts.body = typeof bodyObj === "string" ? bodyObj : JSON.stringify(bodyObj ?? {});
  }
  const res = await fetch(path, opts);
  const elapsedMs = Math.round(performance.now() - t0);
  let data = null;
  try {
    data = await res.json();
  } catch (_err) {
    data = { status: "parse_error", http_status: res.status };
  }
  return { httpStatus: res.status, elapsedMs, data };
}

function statusLabel(st) {
  return { active: "em uso", suspended: "suspenso", superseded: "revisão antiga" }[st] || st;
}

function columnIndex(epistemeClass) {
  if (epistemeClass === "30_Fontes") return 0;
  if (epistemeClass === "10_Entidades" || epistemeClass === "40_Avaliacoes") return 1;
  if (epistemeClass === "20_Afirmacoes") return 2;
  return 3;
}

function statusBadgeClass(st) {
  if (st === "active" || st === "verified") return "badge badge-active";
  if (st === "suspended" || st === "stale") return "badge badge-suspended";
  if (st === "superseded") return "badge badge-superseded";
  return "badge badge-danger";
}

async function refreshDashboard() {
  const [hRes, gRes] = await Promise.all([
    gwFetch("/api/v1/health"),
    gwFetch("/api/v1/graph?include_superseded=true")
  ]);
  if (hRes.httpStatus === 200 && hRes.data) {
    const h = hRes.data;
    document.getElementById("hdr-mode").textContent =
      h.embeddings && h.embeddings.available ? "Busca por texto, ligações e vetores." : "Busca por texto e ligações.";
    document.getElementById("kpi-gen").textContent = (h.generation || "--").slice(0, 12);
    document.getElementById("kpi-gen").title = h.generation || "";
    document.getElementById("kpi-issues").textContent =
      (h.structural_issues && h.structural_issues.length)
        ? h.structural_issues.length + " problemas"
        : "íntegro";
    document.getElementById("kpi-active").textContent = h.counts.active_records;
    document.getElementById("kpi-total").textContent = "de " + h.counts.total_records + " registros";
    document.getElementById("kpi-suspended").textContent = h.counts.suspended_records;
    document.getElementById("kpi-superseded").textContent = h.counts.superseded_revisions;
    document.getElementById("kpi-receipts").textContent = h.counts.receipts_total;
    document.getElementById("kpi-receipts-detail").textContent =
      h.counts.receipts_verified + " válidos, " + h.counts.receipts_stale + " vencidos";
  }
  if (gRes.httpStatus === 200 && gRes.data) {
    graphState = gRes.data;
    if (selectedNodeId && graphState.nodes.some(n => n.id === selectedNodeId && !n.is_historical_snapshot)) {
      await selectNode(selectedNodeId, false);
    }
    renderSvgGraph();
  }
}

function renderSvgGraph() {
  const svg = document.getElementById("lineage-svg");
  while (svg.firstChild) svg.removeChild(svg.firstChild);

  const visibleNodes = graphState.nodes.filter(n => {
    if (activeFilter === "all") return !n.is_historical_snapshot;
    return n.status === activeFilter;
  });

  if (!visibleNodes.length) {
    svg.setAttribute("viewBox", "0 0 920 320");
    const txt = document.createElementNS(SVG_NS, "text");
    txt.setAttribute("x", "460");
    txt.setAttribute("y", "160");
    txt.setAttribute("text-anchor", "middle");
    txt.setAttribute("fill", "var(--soft)");
    txt.setAttribute("font-size", "14");
    txt.textContent = "Nada aqui ainda. Libere a escrita e carregue o exemplo.";
    svg.appendChild(txt);
    return;
  }

  const defs = document.createElementNS(SVG_NS, "defs");
  const makeMarker = (id, color) => {
    const m = document.createElementNS(SVG_NS, "marker");
    m.setAttribute("id", id);
    m.setAttribute("viewBox", "0 0 10 10");
    m.setAttribute("refX", "9");
    m.setAttribute("refY", "5");
    m.setAttribute("markerWidth", "6");
    m.setAttribute("markerHeight", "6");
    m.setAttribute("orient", "auto-start-reverse");
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", "M 0 1 L 10 5 L 0 9 z");
    p.setAttribute("fill", color);
    m.appendChild(p);
    return m;
  };
  defs.appendChild(makeMarker("arrow-active", "var(--soft)"));
  defs.appendChild(makeMarker("arrow-upstream", "var(--blue)"));
  defs.appendChild(makeMarker("arrow-suspended", "var(--red)"));
  svg.appendChild(defs);

  const cols = [[], [], [], []];
  const colTitles = ["Fontes", "Pessoas, projetos, avaliações", "Afirmações", "Conclusões"];
  visibleNodes.forEach(n => cols[columnIndex(n.episteme_class)].push(n));

  const maxRows = Math.max(1, ...cols.map(c => c.length));
  const width = 960;
  const height = 60 + maxRows * 96;
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const colX = [2, 256, 510, 762];
  const nodeW = 196;
  const nodeH = 72;
  const pos = new Map();

  colTitles.forEach((label, idx) => {
    const hdr = document.createElementNS(SVG_NS, "text");
    hdr.setAttribute("x", String(colX[idx]));
    hdr.setAttribute("y", "28");
    hdr.setAttribute("fill", "var(--soft)");
    hdr.setAttribute("font-size", "13");
    hdr.textContent = label;
    svg.appendChild(hdr);
  });

  cols.forEach((list, cIdx) => {
    list.forEach((n, rIdx) => {
      pos.set(n.id, { x: colX[cIdx], y: 44 + rIdx * 94, node: n });
    });
  });

  const upstreamSet = new Set(
    selectedLineage ? (selectedLineage.upstream.upstream_nodes || []).map(u => u.id) : []
  );
  const downstreamMap = new Map(
    selectedLineage ? (selectedLineage.downstream.dependents || []).map(d => [d.id, d.status]) : []
  );

  const edgeGroup = document.createElementNS(SVG_NS, "g");
  (graphState.edges || []).forEach(e => {
    const fromP = pos.get(e.from);
    const toP = pos.get(e.to);
    if (!fromP || !toP) return;

    const inSelectedChain = selectedNodeId && (
      (e.from === selectedNodeId && upstreamSet.has(e.to)) ||
      (upstreamSet.has(e.from) && upstreamSet.has(e.to)) ||
      (e.to === selectedNodeId && downstreamMap.has(e.from)) ||
      (downstreamMap.has(e.from) && downstreamMap.has(e.to))
    );

    const x1 = toP.x + nodeW;
    const y1 = toP.y + nodeH / 2;
    const x2 = fromP.x;
    const y2 = fromP.y + nodeH / 2;
    const dx = Math.max(45, Math.abs(x2 - x1) * 0.45);

    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`);
    path.setAttribute("fill", "none");

    const isBroken = e.outdated || e.link_status !== "active";
    let stroke = isBroken ? "var(--red)" : "var(--soft)";
    let marker = isBroken ? "url(#arrow-suspended)" : "url(#arrow-active)";
    let sw = "1.4";
    if (inSelectedChain) {
      stroke = isBroken ? "var(--red)" : "var(--blue)";
      marker = isBroken ? "url(#arrow-suspended)" : "url(#arrow-upstream)";
      sw = "2.2";
    }
    path.setAttribute("stroke", stroke);
    path.setAttribute("stroke-width", sw);
    if (isBroken) path.setAttribute("stroke-dasharray", "6 4");
    if (selectedNodeId && !inSelectedChain) path.setAttribute("opacity", "0.22");
    path.setAttribute("marker-end", marker);
    edgeGroup.appendChild(path);
  });
  svg.appendChild(edgeGroup);

  const nodeGroup = document.createElementNS(SVG_NS, "g");
  pos.forEach(({ x, y, node }) => {
    const g = document.createElementNS(SVG_NS, "g");
    g.setAttribute("tabindex", "0");
    g.setAttribute("role", "button");
    g.setAttribute("aria-label", `${node.title || node.id}, ${statusLabel(node.status)}`);

    const isSelected = node.id === selectedNodeId;
    const isUp = upstreamSet.has(node.id);
    const isDown = downstreamMap.has(node.id);
    if (selectedNodeId && !isSelected && !isUp && !isDown) {
      g.setAttribute("opacity", "0.32");
      const backing = document.createElementNS(SVG_NS, "rect");
      backing.setAttribute("x", String(x));
      backing.setAttribute("y", String(y));
      backing.setAttribute("width", String(nodeW));
      backing.setAttribute("height", String(nodeH));
      backing.setAttribute("fill", "var(--paper)");
      nodeGroup.appendChild(backing);
    }

    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(nodeW));
    rect.setAttribute("height", String(nodeH));
    rect.setAttribute("fill", isSelected ? "var(--wash)" : "var(--paper)");

    rect.setAttribute("stroke", isSelected ? "var(--blue)" : "var(--soft)");
    rect.setAttribute("stroke-width", isSelected ? "2" : "1");
    g.appendChild(rect);

    const pill = document.createElementNS(SVG_NS, "text");
    pill.setAttribute("x", String(x + 10));
    pill.setAttribute("y", String(y + 21));
    pill.setAttribute("fill", node.status === "suspended" ? "var(--red)" : "var(--soft)");
    pill.setAttribute("font-size", "12");
    pill.textContent = `${statusLabel(node.status)}, revisão ${node.revision}`;
    g.appendChild(pill);

    const title = document.createElementNS(SVG_NS, "text");
    title.setAttribute("x", String(x + 10));
    title.setAttribute("y", String(y + 42));
    title.setAttribute("fill", "var(--ink)");
    title.setAttribute("font-size", "15");
    title.setAttribute("font-weight", "700");
    title.setAttribute("font-family", "var(--serif)");
    const rawTitle = String(node.title || node.id);
    title.textContent = rawTitle.length > 23 ? rawTitle.slice(0, 22).trimEnd() + "…" : rawTitle;
    g.appendChild(title);
    const full = document.createElementNS(SVG_NS, "title");
    full.textContent = rawTitle;
    g.appendChild(full);

    const shaTxt = document.createElementNS(SVG_NS, "text");
    shaTxt.setAttribute("x", String(x + 10));
    shaTxt.setAttribute("y", String(y + 60));
    shaTxt.setAttribute("fill", "var(--soft)");
    shaTxt.setAttribute("font-size", "10.5");
    shaTxt.setAttribute("font-family", "monospace");
    shaTxt.textContent = String(node.sha256 || "").slice(0, 16);
    g.appendChild(shaTxt);
    if (node.status === "suspended") {
      const strike = document.createElementNS(SVG_NS, "path");
      const a = x + 10, b = y + nodeH - 8, c = x + nodeW - 10, d = y + 26, t = (c - a) / 3;
      strike.setAttribute("d", `M${a} ${b}C${a + t} ${b - 22} ${c - t} ${d + 22} ${c} ${d}`);
      strike.setAttribute("fill", "none");
      strike.setAttribute("stroke", "var(--red)");
      strike.setAttribute("stroke-width", "2.6");
      strike.setAttribute("stroke-linecap", "round");
      g.appendChild(strike);
    }

    const open = () => selectNode(node.record_id || node.id, true);
    g.addEventListener("click", open);
    g.addEventListener("keydown", ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); }
    });
    nodeGroup.appendChild(g);
  });
  svg.appendChild(nodeGroup);
}

async function selectNode(recordId, rerender = true) {
  selectedNodeId = recordId;
  const res = await gwFetch("/api/v1/lineage/" + encodeURIComponent(recordId));
  if (res.httpStatus !== 200 || !res.data || res.data.status !== "ok") {
    selectedLineage = null;
    return;
  }
  selectedLineage = res.data;
  renderInspector(res.data);
  if (rerender) renderSvgGraph();
}

function renderInspector(lin) {
  const rec = lin.record;
  const badge = document.getElementById("insp-status-badge");
  badge.className = statusBadgeClass(rec.status);
  badge.textContent = `${statusLabel(rec.status)}, revisão ${rec.revision}`;

  const container = document.getElementById("inspector-body");
  container.innerHTML = "";

  const meta = document.createElement("div");
  meta.innerHTML = `
    <h2 style="margin:4px 0 8px">${escapeHtml(rec.title)}</h2>
    <div class="kv-row"><span class="sub">Pasta</span><span>${escapeHtml(rec.folder)}</span></div>
    <div class="kv-row"><span class="sub">Dependem dele</span><span>${escapeHtml(lin.impact.total_downstream_dependents)} (${escapeHtml(lin.impact.suspended_dependents_count)} fora de uso)</span></div>
    <div class="sub" style="margin-top:6px">Hash do arquivo (SHA-256)</div>
    <div class="hash-box mono">${escapeHtml(rec.sha256)}</div>
  `;
  container.appendChild(meta);

  const upSec = document.createElement("div");
  upSec.className = "inspector-section";
  const upSources = lin.upstream.primary_sources || [];
  upSec.innerHTML = `<h3>De onde veio</h3>`;
  if (!upSources.length) {
    const p = document.createElement("p");
    p.className = "sub";
    p.textContent = rec.record_type === "source" ? "É uma fonte: não depende de outro registro." : "Nenhuma fonte ligada a ele.";
    upSec.appendChild(p);
  } else {
    upSources.forEach(src => {
      const item = document.createElement("div");
      item.className = "list-item";
      const mismatch = src.outdated ? `cita a revisão ${src.pinned_revision}, a atual é a ${src.current_revision}` : `revisão ${src.pinned_revision}, atual`;
      item.innerHTML = `<strong>${escapeHtml(src.title)}</strong> <span class="${statusBadgeClass(src.outdated ? "suspended" : "active")}">${escapeHtml(mismatch)}</span>`;
      item.addEventListener("click", () => selectNode(src.record_id, true));
      upSec.appendChild(item);
    });
  }
  container.appendChild(upSec);

  const downSec = document.createElement("div");
  downSec.className = "inspector-section";
  const deps = lin.downstream.dependents || [];
  downSec.innerHTML = `<h3>O que depende dele</h3>`;
  if (!deps.length) {
    const p = document.createElement("p");
    p.className = "sub";
    p.textContent = "Nenhum registro.";
    downSec.appendChild(p);
  } else {
    deps.forEach(dep => {
      const item = document.createElement("div");
      item.className = "list-item" + (dep.status === "suspended" ? " withdrawn" : "");
      item.innerHTML = `
        <strong>${escapeHtml(dep.title)}</strong>
        <div class="${statusBadgeClass(dep.status)}">${escapeHtml(statusLabel(dep.status))}${dep.hop_distance > 1 ? `, a ${escapeHtml(dep.hop_distance)} passos` : ""}</div>
      `;
      item.addEventListener("click", () => selectNode(dep.id, true));
      downSec.appendChild(item);
    });
  }
  container.appendChild(downSec);

  if (rec.revision_diff && rec.revision_diff.length) {
    const diffSec = document.createElement("div");
    diffSec.className = "inspector-section";
    diffSec.innerHTML = `<h3>O que mudou na revisão ${escapeHtml(rec.revision)}</h3>`;
    const pre = document.createElement("div");
    pre.className = "diff-view";
    rec.revision_diff.forEach(line => {
      const ln = document.createElement("div");
      if (line.startsWith("+") && !line.startsWith("+++")) ln.className = "diff-add";
      else if (line.startsWith("-") && !line.startsWith("---")) ln.className = "diff-del";
      else if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")) ln.className = "diff-hdr";
      ln.textContent = line;
      pre.appendChild(ln);
    });
    diffSec.appendChild(pre);
    container.appendChild(diffSec);
  }
}

function applyPreset() {
  const preset = document.getElementById("rest-preset").value;
  const methodEl = document.getElementById("rest-method");
  const pathEl = document.getElementById("rest-path");
  const bodyEl = document.getElementById("rest-body");
  const firstNode = selectedNodeId || (graphState.nodes[0] ? graphState.nodes[0].id : "<record_id>");
  const firstSource = (graphState.nodes.find(n => n.record_type === "source") || {}).id || "<source_id>";

  if (preset === "health") {
    methodEl.value = "GET";
    pathEl.value = "/api/v1/health";
    bodyEl.value = "";
  } else if (preset === "graph") {
    methodEl.value = "GET";
    pathEl.value = "/api/v1/graph?include_superseded=true";
    bodyEl.value = "";
  } else if (preset === "lineage") {
    methodEl.value = "GET";
    pathEl.value = "/api/v1/lineage/" + firstNode;
    bodyEl.value = "";
  } else if (preset === "post_source") {
    methodEl.value = "POST";
    pathEl.value = "/api/v1/sources";
    bodyEl.value = JSON.stringify({
      operation_key: "webhook-src-" + Date.now(),
      title: "Telemetria Financeira Microsserviço Billing",
      source_kind: "document",
      content: JSON.stringify({ servico: "billing-api", capex_brl: 30000, opex_brl: 90000, sla_bps: 9990 }, null, 2)
    }, null, 2);
  } else if (preset === "rectify_source") {
    methodEl.value = "POST";
    pathEl.value = "/api/v1/sources/rectify";
    bodyEl.value = JSON.stringify({
      operation_key: "rectify-" + Date.now(),
      record_id: firstSource,
      expected_revision: 1,
      reason: "Reajuste auditado da premissa contratual primária",
      content: JSON.stringify({ servico: "gateway-cluster", capex_brl: 50000, opex_brl: 195000, sla_bps: 9950 }, null, 2)
    }, null, 2);
  } else if (preset === "post_knowledge") {
    methodEl.value = "POST";
    pathEl.value = "/api/v1/knowledge";
    bodyEl.value = JSON.stringify({
      operation_key: "know-ent-" + Date.now(),
      record_type: "entity",
      title: "Serviço de Pagamentos Core",
      payload: {
        entity_kind: "project",
        purpose: "Integração governada via HTTP Gateway",
        project_status: "active",
        identity_status: "identified",
        origin_refs: [{ record_id: firstSource, revision: 1 }]
      }
    }, null, 2);
  } else if (preset === "verify_claims") {
    methodEl.value = "POST";
    pathEl.value = "/api/v1/verify-claims";
    bodyEl.value = JSON.stringify({
      operation_key: "verify-" + Date.now(),
      claims: [
        { id: "sla_bps", kind: "field", value: 9995, refs: [{ record_id: firstSource, revision: 1, path: "/sla_bps" }] }
      ]
    }, null, 2);
  } else if (preset === "search") {
    methodEl.value = "POST";
    pathEl.value = "/api/v1/search";
    bodyEl.value = JSON.stringify({ query: "latência orçamento arquitetura", limit: 8, depth: 1 }, null, 2);
  }
}

async function seedDemoViaRest() {
  const sDoc = await gwFetch("/api/v1/sources", "POST", {
    operation_key: "ui-demo-src-cotacao",
    title: "Cotação Cluster Inferência #GW-01",
    source_kind: "document",
    content: JSON.stringify({
      fornecedor: "AtlasCompute",
      capex_brl: 40000,
      opex_brl: 160000,
      sla_bps: 9995,
      etapas: {
        e1: ["nodo_gpu", "requires", "rede_rdma"],
        e2: ["rede_rdma", "requires", "homologacao_sec"]
      }
    }, null, 2)
  });
  const sAta = await gwFetch("/api/v1/sources", "POST", {
    operation_key: "ui-demo-src-ata",
    title: "Ata Comitê de Arquitetura",
    source_kind: "conversation",
    content: "Clara Mendes informou que o teto anual aprovado para inferência é 210000 reais."
  });
  if (!sDoc.data.record || !sAta.data.record) {
    await refreshDashboard();
    return;
  }
  const refDoc = sDoc.data.rev_ref;
  const refAta = sAta.data.rev_ref;

  const ent = await gwFetch("/api/v1/knowledge", "POST", {
    operation_key: "ui-demo-ent-clara",
    record_type: "entity",
    title: "Clara Mendes",
    payload: {
      entity_kind: "person",
      display_name: "Clara Mendes",
      aliases: ["Clara"],
      identity_status: "identified",
      origin_refs: [refAta]
    }
  });
  if (ent.data.record) {
    const asrt = await gwFetch("/api/v1/knowledge", "POST", {
      operation_key: "ui-demo-assert-teto",
      record_type: "assertion",
      title: "Teto anual relatado por Clara Mendes",
      payload: {
        subject_ref: ent.data.rev_ref,
        predicate: "reports_value",
        nature: "third_party_report",
        asserted_by: "http_gateway_ui",
        source_refs: [refAta],
        value: { type: "number", content: 210000, unit: "BRL" },
        attribution_evidence: {
          source_ref: refAta,
          quote: "Clara Mendes informou que o teto anual aprovado para inferência é 210000 reais."
        },
        context_description: "Comitê de Arquitetura"
      }
    });
    if (asrt.data.record) {
      await gwFetch("/api/v1/knowledge", "POST", {
        operation_key: "ui-demo-syn-parecer",
        record_type: "synthesis",
        title: "Parecer de Enquadramento Financeiro AtlasCompute",
        payload: {
          synthesis_kind: "knowledge_summary",
          content: "Custo de 1º ano de R$ 200.000 respeita o limite de R$ 210.000 aprovado por Clara Mendes.",
          scope: "Cotação #GW-01 v1 + Ata Comitê v1",
          basis_refs: [refDoc, asrt.data.rev_ref],
          limitations: ["Qualquer revisão da cotação suspende este parecer automaticamente."],
          coverage_status: "supported_within_scope",
          as_of: "2026-11-17"
        }
      });
    }
  }
  await gwFetch("/api/v1/verify-claims", "POST", {
    operation_key: "ui-demo-receipt-v1",
    claims: [
      {
        id: "custo_total_ano1",
        kind: "sum",
        value: 200000,
        refs: [
          { record_id: refDoc.record_id, revision: refDoc.revision, path: "/capex_brl" },
          { record_id: refDoc.record_id, revision: refDoc.revision, path: "/opex_brl" }
        ]
      },
      {
        id: "cadeia_rdma",
        kind: "chain",
        value: ["nodo_gpu", "requires", "homologacao_sec"],
        refs: [
          { record_id: refDoc.record_id, revision: refDoc.revision, path: "/etapas/e1" },
          { record_id: refDoc.record_id, revision: refDoc.revision, path: "/etapas/e2" }
        ]
      }
    ]
  });
  selectedNodeId = refDoc.record_id;
  await refreshDashboard();
}

async function rectifyDemoSource() {
  const src = graphState.nodes.find(n => n.record_type === "source" && !n.is_historical_snapshot && n.revision === 1 && n.title.startsWith("Cotação"));
  if (!src) {
    document.getElementById("rest-output").textContent = "Carregue o exemplo primeiro.";
    return;
  }
  const res = await gwFetch("/api/v1/sources/rectify", "POST", {
    operation_key: "ui-demo-rectify-" + src.id.slice(0, 8),
    record_id: src.id,
    expected_revision: 1,
    reason: "Reajuste tarifário do fornecedor alterou OpEx anual para R$ 195.000",
    content: JSON.stringify({
      fornecedor: "AtlasCompute",
      capex_brl: 40000,
      opex_brl: 195000,
      sla_bps: 9980,
      etapas: {
        e1: ["nodo_gpu", "requires", "rede_rdma"],
        e2: ["rede_rdma", "requires", "homologacao_sec"]
      }
    }, null, 2)
  });
  document.getElementById("rest-status-pill").textContent = "HTTP " + res.httpStatus + ", " + res.elapsedMs + " ms";
  document.getElementById("rest-output").textContent = JSON.stringify(res.data, null, 2);
  selectedNodeId = src.id;
  await refreshDashboard();
}

async function unlockWriteMode() {
  const input = document.getElementById("operator-write-token");
  const candidate = input.value.trim();
  const pill = document.getElementById("rest-status-pill");
  if (!candidate) {
    pill.className = "badge badge-danger";
    pill.textContent = "Token vazio";
    document.getElementById("rest-output").textContent = "Informe o token do operador.";
    return;
  }
  const check = await gwFetch("/api/v1/health", "GET", null, candidate);
  if (check.httpStatus === 200 && check.data && check.data.auth_scope === "read_write") {
    operatorWriteToken = candidate;
    currentAuthScope = "read_write";
    input.value = "";
    updateWriteControlsUi();
    pill.className = "badge badge-active";
    pill.textContent = "Escrita liberada";
    document.getElementById("rest-output").textContent = JSON.stringify(
      { status: "ok", auth_scope: "read_write", note: "Token mantido apenas em memória JS desta aba." },
      null,
      2
    );
    await refreshDashboard();
  } else {
    operatorWriteToken = "";
    currentAuthScope = "read_only";
    updateWriteControlsUi();
    pill.className = "badge badge-danger";
    pill.textContent = "Token recusado (HTTP " + check.httpStatus + ")";
    document.getElementById("rest-output").textContent = JSON.stringify(check.data, null, 2);
  }
}

function lockWriteMode() {
  operatorWriteToken = "";
  currentAuthScope = "read_only";
  document.getElementById("operator-write-token").value = "";
  updateWriteControlsUi();
  const pill = document.getElementById("rest-status-pill");
  pill.className = "badge";
  pill.textContent = "Somente leitura";
}

document.getElementById("btn-unlock-write").addEventListener("click", unlockWriteMode);
document.getElementById("btn-lock-write").addEventListener("click", lockWriteMode);
document.getElementById("operator-write-token").addEventListener("keydown", ev => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    unlockWriteMode();
  }
});

document.getElementById("btn-refresh").addEventListener("click", refreshDashboard);
document.getElementById("btn-seed").addEventListener("click", seedDemoViaRest);
document.getElementById("btn-rectify-demo").addEventListener("click", rectifyDemoSource);
document.getElementById("btn-clear-selection").addEventListener("click", () => {
  selectedNodeId = null;
  selectedLineage = null;
  document.getElementById("insp-status-badge").className = "badge";
  document.getElementById("insp-status-badge").textContent = "Nenhum registro escolhido";
  document.getElementById("inspector-body").innerHTML = "";
  renderSvgGraph();
});

document.querySelectorAll("#status-filters button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#status-filters button").forEach(b => b.classList.remove("active-filter"));
    btn.classList.add("active-filter");
    activeFilter = btn.getAttribute("data-filter") || "all";
    renderSvgGraph();
  });
});

document.getElementById("btn-quick-search").addEventListener("click", async () => {
  const q = document.getElementById("quick-search-input").value.trim();
  if (!q) return;
  const res = await gwFetch("/api/v1/search", "POST", { query: q, limit: 10, depth: 1 });
  document.getElementById("rest-status-pill").textContent = "HTTP " + res.httpStatus + ", " + res.elapsedMs + " ms";
  document.getElementById("rest-output").textContent = JSON.stringify(res.data, null, 2);
  if (res.data && res.data.results && res.data.results.length) {
    await selectNode(res.data.results[0].id, true);
  }
});

document.getElementById("rest-preset").addEventListener("change", applyPreset);
document.getElementById("btn-send-rest").addEventListener("click", async () => {
  const method = document.getElementById("rest-method").value;
  const path = document.getElementById("rest-path").value.trim();
  const rawBody = document.getElementById("rest-body").value;
  const res = await gwFetch(path, method, method === "GET" ? null : rawBody);
  const pill = document.getElementById("rest-status-pill");
  pill.className = res.httpStatus < 400 ? "badge badge-active" : "badge badge-danger";
  pill.textContent = `HTTP ${res.httpStatus}, ${res.elapsedMs} ms`;
  document.getElementById("rest-output").textContent = JSON.stringify(res.data, null, 2);
  if (method === "POST" && res.httpStatus < 300) {
    await refreshDashboard();
  }
});

window.addEventListener("DOMContentLoaded", async () => {
  updateWriteControlsUi();
  await refreshDashboard();
  applyPreset();
});
})();
</script>
</body>
</html>
"""


def render_gateway_html(ui_token: str) -> bytes:
    """Injeta com segurança JSON o token de sessão local da interface web."""
    safe_json_literal = json.dumps(ui_token)
    return GATEWAY_HTML_TEMPLATE.replace("__GW_UI_TOKEN_JSON__", safe_json_literal).encode("utf-8")
