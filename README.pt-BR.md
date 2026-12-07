# Epistemic Memory Core — Protocolo Local de Memória Auditável

> **Memória transacional local-first para agentes de IA que invalida automaticamente conclusões obsoletas quando uma fonte muda.**
>
> Governança determinística de premissas, verificação formal de alegações na biblioteca padrão, firewall anti-falsa atribuição e busca híbrida ONNX sobre SQLite + Markdown — utilizável diretamente via CLI e bancadas web locais, ou conectado a **xAI Grok**, **OpenAI**, **Claude**, **Gemini** e **LangGraph** via **MCP (33 ferramentas canônicas PT-BR + 13 ferramentas em inglês via `emc-mcp-en`)**, **SDK Python (`EpistemicAgentGuard`)** e **Gateway HTTP/REST**.

🇺🇸 [Read in English](README.md) · [Resultados de Benchmark](benchmarks/RESULTS.md) · [Epistemic Dossier Studio](apps/dossie_studio/README.md) · [Agent Memory SDK](apps/agent_memory_sdk/README.md) · [HTTP Gateway](apps/http_gateway/README.md) · [Manual Normativo (17 Capítulos)](00_Manual/indice-manual-cerebro.md) · [Arquitetura Detalhada](docs/guias/ARQUITETURA.md) · [Privacy Policy](PRIVACY.md) · [Security](SECURITY.md)

[![CI](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml/badge.svg)](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml)
[![M8ven Score](https://m8ven.ai/badge/mcp/leoguimaraes49-epistemic-memory-core-19kbfa?v=61b230699d7b3e147b2f0bc30c189d6e)](https://m8ven.ai/mcp/leoguimaraes49-epistemic-memory-core-19kbfa?s=readme)
[![Python 3.11 | 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](https://www.python.org/)
[![MCP 1.26](https://img.shields.io/badge/protocol-MCP%201.26%20%7C%20SDK%20%7C%20REST-purple.svg)](https://modelcontextprotocol.io/)
[![ONNX Local](https://img.shields.io/badge/embeddings-E5--multilingual%20(ONNX%20Local)-green.svg)](https://github.com/microsoft/onnxruntime)
[![SQLite + Markdown](https://img.shields.io/badge/storage-SQLite%20%2B%20Markdown-orange.svg)](https://obsidian.md/)
[![28 suítes](https://img.shields.io/badge/testes-28%20su%C3%ADtes-blue.svg)](#busca-vetorial-local-e-bateria-de-28-suítes-automatizadas)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![v0.5.9](https://img.shields.io/badge/version-v0.5.9-blueviolet.svg)](https://github.com/leoguimaraes49/epistemic-memory-core/releases/tag/v0.5.9)

![Stale-on-Write Cascade Demo](docs/demo-stale-cascade.gif)

> *Captura real do motor (`900×500` GIF89a, reproduzível via [`scripts/generate_demo_asset.py`](scripts/generate_demo_asset.py); alternativa vetorial: [`docs/demo-stale-cascade.svg`](docs/demo-stale-cascade.svg)): retificar uma cotação de engenharia (`Rev 1 -> Rev 2`) suspende instantaneamente 5 registros derivados dependentes, marca o recibo `lab-assurance-2` como `stale` e exclui todos os 5 registros obsoletos da busca (`excluded_stale=5`) com **0 chamadas extras de LLM**.*

![Visão Geral da Arquitetura](docs/arquitetura.jpg)

> Para os fluxogramas Mermaid por cenário, diagrama de sequência transacional, tabela dos 25 módulos em `src/` e índice completo dos 17 capítulos normativos, consulte [`docs/guias/ARQUITETURA.md`](docs/guias/ARQUITETURA.md).

---

## Benchmark: Baseline RAG vs. Epistemic Memory Core

Avaliação determinística em **28 casos concretos de falha** cobrindo 4 classes + **4/4 controles positivos** (detalhamento por caso em [`benchmarks/RESULTS.md`](benchmarks/RESULTS.md)):

| Métrica | Baseline RAG | Epistemic Memory Core | Casos |
| :--- | :---: | :---: | :---: |
| **Taxa de Vazamento *Stale*** (pós-retificação) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Taxa de Falsa Atribuição** (`atribuicao.py`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Taxa de Aceitação de Alegação Falsa** (`lab-assurance-2`) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Taxa de Deriva em Replay** (reinícios e edições) | **100.0%** (7/7) | **0.0%** (0/7) | 7 |
| **Taxa Global de Falha Epistêmica** | **100.0%** | **0.0%** | 28 |
| **Chamadas Extras de LLM Exigidas** | **0** | **0** | — |
| **Latência de Fluxo Multi-Etapa P50 / P95** *(1–8 ops encadeadas/caso)* | 0.20 ms / 0.96 ms *(só RAM)* | 58.98 ms / 518.14 ms *(disco ACID)* | 28 |
| **Latência por Operação P50** *(Firewall / Recall Quente / Escrita ACID)* | — / — / 19.80 ms *(SQLite `FULL`)* | 8.84 ms / 31.66 ms / 61.32 ms | 5 exec. |
| **Controles Positivos Aprovados** | — | **4/4** | 4 |

> **Nota sobre latência:** O P50/P95 por caso abrange desde checagens unitárias até fluxos de 7–8 escritas ACID encadeadas + reinícios do cliente frente a um `dict` volátil em RAM. No mesmo disco, um Baseline RAG com SQLite `PRAGMA synchronous=FULL` já consome **19.80 ms** por escrita simples e **65.88 ms** no fluxo `stale-01` de 4 etapas mantendo **100.0%** de vazamento *stale*; o EMC entrega **0.0% de falhas** com **8.84 ms** no bloqueio de firewall, **31.66 ms** em *recall* quente (**36.24 ms** frio), **40.10 ms** em prova `lab-assurance-2` (**11.57 ms** em replay), **61.32 ms** em escrita durável e **105.60 ms** em retificação + cascata (detalhes em [`benchmarks/RESULTS.md`](benchmarks/RESULTS.md)).

Reproduza localmente (workspaces temporários em `testes_temporarios/`, limpos automaticamente ao final):
```powershell
$env:CEREBRO_PESSOAL_ACESSO = "permitido"; $env:PYTHONUTF8 = "1"; $env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe benchmarks/stale_rag_vs_emc.py --markdown
```

---

## O que o motor resolve

1. **Deriva de premissas sem invalidação:** quando uma fonte primária (`30_Fontes`) é retificada ou excluída, sínteses, escores e comprovantes dependentes são suspensos automaticamente em cascata (*stale-on-write*), mantendo histórico de revisões e raio de impacto auditável (`Knowledge.lineage`).
2. **Falsa atribuição de autoria:** o firewall determinístico (`src/atribuicao.py`) valida entidades pessoais, apelidos, pronomes e citações literais antes da gravação, bloqueando trocas de interlocutor, métricas numéricas cruzadas e vazamento de primeira pessoa em documentos externos.
3. **Leituras sujas, escrita truncada e divergência em replay:** toda mutação exige `operation_key`, registra proposta em SQLite (`PRAGMA synchronous=FULL`), retém trava exclusiva de sistema operacional até o `COMMIT` e emite recibos históricos imutáveis por operação — isolando a prova da revisão original de qualquer `current_state` consultado depois.
4. **Mistura entre relato observado e inferência:** fontes primárias (`30_Fontes`) permanecem fisicamente separadas do conhecimento derivado (`10_Entidades`, `20_Afirmacoes`, `50_Sinteses`), com verificação formal de alegações (`field` RFC-6901, `sum` estrito e `chain` acíclico) na biblioteca padrão (`lab-assurance-2`), sem chamadas a LLMs.

---

## Ecossistema Incluso (100% Funcional Sem IA Obrigatória)

| Componente | Papel e Superfície de Uso | Requisitos de IA |
| :--- | :--- | :--- |
| [`src/`](src/) ([Arquitetura](docs/guias/ARQUITETURA.md)) | **Motor Core, Servidor MCP (`ponte_pessoal.py`, 33 ferramentas), CLI (`emc` / `linhagem`), Painel (`:8080`) e Autoevolução (`melhorias.py`):** persistência ACID, busca híbrida RRF e laboratório determinístico de 4 classes. | **Nenhuma** (MCP opcional) |
| [`apps/dossie_studio/`](apps/dossie_studio/README.md) | **Epistemic Dossier Studio (`emc-dossie`, `:8090`):** bancada web e CLI para auditoria de cotações de engenharia, contratos jurídicos e protocolos de pesquisa com simulação *stale-on-write*. | **Nenhuma** |
| [`apps/agent_memory_sdk/`](apps/agent_memory_sdk/README.md) | **Agent Memory SDK (`in-process`), Servidor MCP em Inglês (`emc-mcp-en`, 13 ferramentas) e `EpistemicAgentGuard` (`grok_guard.py`):** cliente Python tipado, guardrail autoverificável em stdlib pura para **xAI Grok / OpenAI (compatível)** com relatórios HTML/JSON em modo escuro, além de esquemas para Gemini e LangGraph. | **Opcional** (demo offline sem API key inclusa) |
| [`apps/http_gateway/`](apps/http_gateway/README.md) | **HTTP Gateway & Grafo SVG (`emc-gateway`, `:8095`):** API REST JSON v1 para qualquer linguagem + Inspetor Visual SVG de linhagem com sessão `read_only` na UI e token `Bearer` de operador (`read_write`) para escrita. | **Nenhuma** |

```powershell
# Demonstração em 1 comando do guardrail autoverificável para xAI Grok (zero chaves de API, modo offline)
.\.venv\Scripts\python.exe examples/grok_epistemic_agent.py --offline-demo --cleanup

# Bancada interativa de auditoria (cenários prontos: engenharia_cotacao, juridico_contrato, pesquisa_decisao)
.\.venv\Scripts\python.exe apps/dossie_studio/cli.py --workspace ./testes_temporarios/dossie serve --preload engenharia_cotacao

# Demonstração multiagente do SDK Python (cria e limpa apenas subdiretório descartável próprio)
.\.venv\Scripts\python.exe apps/agent_memory_sdk/cli_demo.py --workspace ./testes_temporarios/sdk-demo --cleanup

# Gateway REST v1 + Inspetor SVG de Linhagem em http://127.0.0.1:8095 e inspeção de linhagem via CLI
.\.venv\Scripts\python.exe apps/http_gateway/cli.py --workspace ./testes_temporarios/gw-demo serve --port 8095 --seed-demo
.\.venv\Scripts\python.exe src/cli.py linhagem <RECORD_ID>
```

---

## Como Começar (Clone Editável vs Pacote Wheel + Autorização de Escopo)

### 1. Instalação (Python 3.11 ou 3.12 — Windows, Linux e macOS)

```powershell
git clone https://github.com/leoguimaraes49/epistemic-memory-core.git
cd epistemic-memory-core
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-execucao04.txt

# Opção A — Desenvolvimento editável no clone (expondo emc, emc-mcp, emc-mcp-en, emc-dashboard, emc-verifier, emc-dossie, emc-gateway):
.\.venv\Scripts\python.exe -m pip install --no-deps -e .

# Opção B — Pacote Wheel autossuficiente (embarca 00_Manual/*.md e config/*.json em emc_resources para rodar fora do clone):
.\.venv\Scripts\python.exe -m pip install --no-deps .
```

*(Em Linux/macOS, substitua `.\.venv\Scripts\python.exe` por `./.venv/bin/python`.)*

### 2. Autorização de Escopo de Workspace (`EMC_SYSTEM`, `EMC_VAULT`, `EMC_AUTHORIZED_ROOTS`)
Por segurança, `nucleo.is_authorized_scope` valida os diretórios **antes** de criar qualquer pasta ou banco SQLite. Por padrão, apenas o par principal (`EMC_SYSTEM` + `EMC_VAULT`) e subpastas sob `testes_temporarios/` são aceitos; caminhos fora de escopo levantam `Invalid("raiz fora do escopo autorizado")` deixando diretórios vazios intocados.

Para operar fora do clone Git (por exemplo, a partir de um `.whl` instalado em outro projeto), autorize explicitamente a pasta externa via **`EMC_AUTHORIZED_ROOTS`** (separado por `;` no Windows ou `:` no Linux/macOS) ou aponte `EMC_SYSTEM` e `EMC_VAULT`:

```powershell
# Exemplo fora do clone Git usando o pacote instalado (emc, emc-gateway, emc-dossie ou SDK Python):
$env:CEREBRO_PESSOAL_ACESSO = "permitido"
$env:EMC_AUTHORIZED_ROOTS = "C:\projetos\meu-workspace-externo"
$env:EMC_GATEWAY_TOKEN = "token-operador-local-secreto"

emc-gateway --workspace "C:\projetos\meu-workspace-externo\auditoria" serve --port 8095 --seed-demo
```

Para inicializar um cofre limpo para o Obsidian dentro do clone:
```powershell
.\.venv\Scripts\python.exe scripts/iniciar-template.py --destino ./meu-cofre --nome "Meu Cofre"
.\.venv\Scripts\python.exe src/dashboard.py   # Painel operacional local em http://127.0.0.1:8080
```

### 3. Fronteira de Confiança Local do HTTP Gateway (`read_only` vs `read_write`)
Em máquinas compartilhadas ou múltiplos agentes locais com níveis distintos de confiança, o bind em `127.0.0.1:8095` separa estritamente inspeção visual e mutação:

| Credencial | Escopo | Operações Permitidas | Comportamento em Escrita (`POST`) |
| :--- | :--- | :--- | :--- |
| `ui_session_token` (embutido em `GET /`) | `read_only` | `GET /api/v1/health`, `/api/v1/graph`, `/api/v1/lineage/<id>` e busca sem mutação canônica | Rejeitado com **`HTTP 403`** (`insufficient_scope`) em `/sources`, `/sources/rectify`, `/knowledge` e `/verify-claims` |
| Token de Operador (`--api-token` / `EMC_GATEWAY_TOKEN`) | `read_write` | Leitura integral + criação, retificação, registro de conhecimento e recibos `lab-assurance-2` | Autorizado via `Authorization: Bearer <token>` (`hmac.compare_digest`) ou desbloqueio em memória no topo da UI |

### 4. Conexão de Agentes de IA (MCP em Inglês `emc-mcp-en`, MCP Canônico e Guardrail xAI Grok)

**Opção A — Servidor MCP em Inglês (`emc-mcp-en`, `stdio`, 13 ferramentas anotadas):**
Expõe `EpistemicMemoryClient` com 5 ferramentas puramente *read-only* (`memory_status`, `blast_radius`, `inspect_lineage`, `read_record`, `read_receipt` — zero escritas em disco, SQLite `mode=ro`, isentas de *rate limit*) e 8 ferramentas com *rate limiting* (`remember_source`, `rectify_source`, `register_entity`, `assert_fact`, `synthesize_knowledge`, `verify_claims`, `recall_context`, `prepare_decision`), impondo `CEREBRO_PESSOAL_ACESSO=permitido` e `is_authorized_scope` antes de criar arquivos:

```json
{
  "mcpServers": {
    "epistemic_memory": {
      "command": "emc-mcp-en",
      "args": ["--workspace", "C:/caminho/workspace-autorizado"],
      "env": {
        "CEREBRO_PESSOAL_ACESSO": "permitido",
        "EMC_AUTHORIZED_ROOTS": "C:/caminho/workspace-autorizado"
      }
    }
  }
}
```
*(Ou execute diretamente no clone com `python apps/agent_memory_sdk/mcp_server_en.py --workspace ...` ou `EMC_WORKSPACE`. Para o servidor MCP canônico completo com 33 ferramentas em português, utilize `emc-mcp` / `src/ponte_pessoal.py`.)*

**Opção B — Guardrail Autoverificável para xAI Grok / OpenAI-Compatível (`EpistemicAgentGuard`):**
Middleware em biblioteca padrão pura ([`apps/agent_memory_sdk/grok_guard.py`](apps/agent_memory_sdk/grok_guard.py)) com TLS estrito, *allowlist* anti-SSRF (`api.x.ai`, `api.openai.com` ou loopback explícito) e redação automática de segredos. Intercepta *loops* de *tool calling*, valida alegações via `lab-assurance-2`, detecta deriva de premissa no meio da sessão (`Rev 1 -> Rev 2`), bloqueia respostas obsoletas, dispara retentativa fundamentada no *diff* e exporta relatório auditável HTML/JSON/Markdown:

```powershell
# Demo offline em 1 comando sem chaves de API (bloqueia falsa atribuição + aprovação Rev 1 -> corrige na Rev 2):
.\.venv\Scripts\python.exe examples/grok_epistemic_agent.py --offline-demo --export-html testes_temporarios/grok_audit.html --cleanup

# Execução ao vivo com xAI Grok (grok-3) em https://api.x.ai/v1:
$env:XAI_API_KEY = "xai-..."; .\.venv\Scripts\python.exe examples/grok_epistemic_agent.py --live --model grok-3 --export-html testes_temporarios/grok_live.html --cleanup
```

O `Agent Memory SDK` também exporta `EpistemicAgentGuard` e esquemas padrão de *function calling* (`client.as_openai_tools()`), compatíveis diretamente com **xAI Grok** (`https://api.x.ai/v1`), OpenAI e Gemini — veja [`apps/agent_memory_sdk/README.md`](apps/agent_memory_sdk/README.md).

Veja também os guias operacionais de [Execução](docs/guias/EXECUCAO.md), [Autonomia](docs/guias/AUTONOMIA.md) e [Execução Integrada](docs/guias/EXECUCAO-INTEGRADA.md).

---

## Estrutura Enxuta do Repositório

```text
├── 00_Manual/                   # Especificação normativa imutável (17 capítulos + manifesto SHA-256)
├── apps/                        # Aplicações e adaptadores sobre os contratos canônicos
│   ├── agent_memory_sdk/        # SDK Python + MCP em Inglês (mcp_server_en.py) + Guardrail xAI Grok (grok_guard.py)
│   ├── dossie_studio/           # Bancada Web (:8090) + CLI para auditoria de decisões, contratos e pesquisa
│   └── http_gateway/            # Gateway REST JSON v1 (:8095) + Inspetor SVG (read_only UI / read_write Bearer)
├── benchmarks/                  # Benchmark reproduzível Baseline RAG vs. EMC (stale_rag_vs_emc.py + RESULTS.md)
├── config/                      # Manifestos operacionais (manual_manifest.json, execucao.json, autonomia.json)
├── docs/                        # Demo animada stale-cascade (GIF/SVG), diagramas e docs/guias/ARQUITETURA.md
├── examples/                    # Exemplos executáveis em 1 comando (grok_epistemic_agent.py)
├── scripts/                     # iniciar-template.py, generate_demo_asset.py, benchmark_escala.py, stress_caos_concorrencia.py
├── src/                         # Motor epistêmico (25 módulos Python + pacote emc_resources no build wheel)
├── tests/                       # 28 suítes oficiais (autoteste) + suítes MCP e showcase/inovação
├── LICENSE                      # Licença MIT (open source aprovada pela OSI)
├── PRIVACY.md / SECURITY.md     # Política de privacidade local-first e política de segurança
├── README.md / README.pt-BR.md  # Documentação principal (EN) e versão em Português (PT-BR)
├── pyproject.toml / setup.py    # Pacote v0.5.9 pronto para PyPI, recursos wheel e 7 CLIs (emc, emc-mcp, emc-mcp-en, emc-dashboard, emc-verifier, emc-dossie, emc-gateway)
└── requirements-execucao04.txt  # Dependências Python fixadas por versão
```

---

## Busca Vetorial Local e Bateria de 28 Suítes Automatizadas

A busca semântica executa `intfloat/multilingual-e5-small` localmente em CPU via ONNX Runtime, conferindo o `SHA-256` antes da carga e persistindo vetores sem perda em `recuperacao.sqlite3` (`packed_f64` binário IEEE-754 por padrão ou `json`, rejeitando formatos com perda como `packed_f32`). Para executar a bateria completa, salve em `modelos/e5-multilingual-small/` (ou aponte `EMC_EMBEDDINGS_DIR`):
- [model.onnx](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx) (470 MB) · [tokenizer.json](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/tokenizer.json) (17 MB)

As **28 suítes oficiais** rodam continuamente em **Ubuntu 24.04 (Python 3.11 e 3.12)**, **macOS 15** e **Windows Server 2022**:
- **Empacotamento Wheel (`1 suíte`):** `testes_empacotamento_wheel.py` — build `.whl` limpo com `emc_resources` e execução real fora do clone.
- **Adaptadores Universais (`3 suítes`):** `testes_agent_sdk.py`, `testes_http_gateway.py` e `testes_dossie_studio.py` — recibos históricos em replay pré/pós-reinício, escopos `read_only`/`read_write`, validação pré-mkdir e `--cleanup` isolado.
- **Hardening, Caos e Escala (`3 suítes`):** `testes_hardening_motor.py`, `testes_fuzz_caos.py` e `testes_auditoria_escala.py` — `Knowledge.lineage`, autocura de BLOBs vetoriais, RFC-6901, fuzzing Unicode e queda abrupta (`os._exit`).
- **Laboratório de Autoevolução (`3 suítes`):** `testes_evolucao_lab.py`, `testes_melhorias_seguranca.py` e `testes_operacao_melhorias.py` — índice SQLite real, isolamento AST e auditoria iterativa de 1.000+ adoções.
- **Núcleo ACID, Fila, Atribuição e MCP (`18 suítes`):** cobertura completa de travas SO, cascata *stale*, firewall de autoria, contratos congelados e protocolo MCP (matriz completa em [`docs/guias/ARQUITETURA.md`](docs/guias/ARQUITETURA.md#6-matriz-das-28-suítes-oficiais-de-teste-tests)).

```powershell
$env:CEREBRO_PESSOAL_ACESSO = "permitido"
.\.venv\Scripts\python.exe src/cli.py autotestes
.\.venv\Scripts\python.exe scripts/stress_caos_concorrencia.py --workers 6 --ops 15
```

*(Em Linux/macOS: `CEREBRO_PESSOAL_ACESSO=permitido ./.venv/bin/python src/cli.py autotestes`.)*

---

## Garantias, Limites Conscientes e Licença

- **Garantias físicas e de protocolo:** integridade por `SHA-256`, cadeias auditáveis de revisão, travas exclusivas por plataforma retidas até o `COMMIT` SQLite (`CreateFileW dwShareMode=0` no Windows; `flock` + `verify_posix_file` em Linux/macOS — veja [Garantias de Execução](00_Manual/manual-cerebro-15-garantias-de-execucao.md#arquivos-controlados-por-plataforma)), validação de escopo pré-escrita e recibos `lab-assurance-2` verificáveis sem LLM.
- **Limites conscientes:** o sistema não inventa diagnósticos nem perfis inferidos, não emite probabilidades sem base empírica, não transmite relatos locais para serviços externos não autorizados e jamais executa autoalteração arbitrária de código ou escalação de privilégios.
- **Privacidade e segurança:** processamento local-first sem telemetria ([`PRIVACY.md`](PRIVACY.md)) e reporte responsável de vulnerabilidades ([`SECURITY.md`](SECURITY.md)), com *rate limiting* em janela deslizante nas superfícies MCP e HTTP locais.
- **Licença:** código aberto sob a **Licença MIT** ([`LICENSE`](LICENSE)), copyright **Leonardo Guimarães (`@leoguimaraes49`)**.
