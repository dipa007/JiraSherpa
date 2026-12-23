# Jira Sherpa (`jsherpa`)

[![PyPI version](https://img.shields.io/pypi/v/jira-sherpa.svg)](https://pypi.org/project/jira-sherpa/)
[![Python 3.12+](https://img.shields.io/pypi/pyversions/jira-sherpa.svg)](https://pypi.org/project/jira-sherpa/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Jira Sherpa** is a secure, governed AI Agile Operations Co-Pilot for Jira Cloud that runs locally as both a **CLI** and a **lightweight Web UI**.

It connects to Jira over **Model Context Protocol (MCP)**, computes sprint risks, WIP limits, and assignee recommendations deterministically in Python, and confines the LLM strictly to read-only synthesis and safe intent routing. Jira mutations are **disabled by default** and require cryptographic human approval, live state revalidation, and an immutable audit log before anything touches your board.

---

## What It Does

- **One-Command Local Onboarding (`jsherpa start`)** — Boots a localhost-only (`127.0.0.1:8765`) FastAPI server protected by a per-launch `HttpOnly` session token and walks you through Jira connection, live project selection, BYOK LLM testing, and automatic team syncing in your browser.
- **CLI & Web UI Parity** — Configuration (`~/.jira-sherpa/`), OS Keychain credentials, per-project team policies, and the SQLite audit database are shared seamlessly between the terminal and browser from any working directory.
- **9 Agile Operations Workflows** — Run sprint inspections, daily standup briefs, backlog triage, sprint shaping, owner recommendations, WIP-safe load balancing, risk surfacing, progress pulses, and retrospective notes.
- **Safe Natural-Language Router (`jsherpa ask`)** — Translates plain-English questions into read-only or gated workflows and blocks destructive or policy-bypass intents (`Delete PROJ-1`, `Close sprint`, `Ignore WIP`) before execution.
- **Deterministic Control Plane + Prompt-Injection Hardening** — Untrusted Jira ticket descriptions and comments are fenced inside `<untrusted_jira_data>` delimiters. The LLM never holds raw Jira write or delete tools.
- **Cryptographic Human-in-the-Loop (HITL) Writes** — Reassignment suggestions (`suggest-owner`, `balance-load`) are saved as dry-run proposals with a canonical SHA-256 payload digest. Applying requires an allowlisted approver's HMAC-SHA256 signature, live Jira pre-state & WIP revalidation, single-use anti-replay enforcement, and an append-only SQLite audit entry.
- **Zero Plaintext Secrets** — API tokens and the auto-generated HMAC signing secret are stored in your OS credential store (**Windows Credential Manager**, **macOS Keychain**, or **Linux Secret Service**) via `keyring`.

---

## Architecture & Security Boundaries

```text
┌────────────────────────────────────────────────────────────────────┐
│  CLI (`jsherpa`)  &  Local Web UI (`127.0.0.1:8765`, HttpOnly)     │
└───────────────────────────────┬────────────────────────────────────┘
                                │
        ┌───────────────────────┴────────────────────────┐
        ▼                                                ▼
┌─────────────────────────────┐        ┌─────────────────────────────┐
│  Untrusted AI Layer         │        │  Deterministic Control Plane│
│  • Safe Intent Router       │        │  • WIP & Capacity Engine    │
│  • Read-Only Synthesis      │        │  • Owner Scoring Rules      │
│  • <untrusted_jira_data>    │        │  • HMAC-SHA256 Proposals    │
│    prompt-injection fences  │        │  • Replay & Stale Checks    │
│  • Zero raw write tools     │        │  • Append-Only SQLite Audit │
└──────────────┬──────────────┘        └──────────────┬──────────────┘
               │                                      │
               └──────────────────┬───────────────────┘
                                  ▼
                 ┌─────────────────────────────────┐
                 │  Jira Cloud via MCP (`stdio`)   │
                 │  (Read-Only by Default)         │
                 └─────────────────────────────────┘
```

---

## Installation (PyPI)

### Prerequisites
- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)** installed (`uv` and `uvx` on `PATH` — required for the default `uvx mcp-atlassian` Jira MCP server)
- A Jira Cloud site URL, Atlassian account email, and [Atlassian API Token](https://id.atlassian.com/manage-profile/security/api-tokens)
- An API key for **DeepSeek**, **Groq**, **OpenAI**, or an OpenAI-compatible endpoint (e.g., Ollama / OpenRouter) — or use `--mock` for offline evaluation

### Install Globally (Recommended)

```bash
uv tool install jira-sherpa
```

This installs both `jsherpa` and `jira-sherpa` executables globally in an isolated environment.

### Instant Zero-Install Launch

```bash
uvx jira-sherpa start
```

### Alternative Install (`pipx` / `pip`)

```bash
pipx install jira-sherpa
# or inside an active virtual environment:
pip install jira-sherpa
```

### Upgrade or Uninstall

```bash
uv tool upgrade jira-sherpa
uv tool uninstall jira-sherpa
```

---

## Quickstart (Under 60 Seconds)

1. **Launch the browser setup wizard:**
   ```bash
   jsherpa start
   ```
2. **Complete the 3 setup cards at `http://127.0.0.1:8765/`:**
   - **Connect Jira Cloud:** Enter your Site URL, Atlassian email, and API token → click **Test Connection & Load Projects** → pick your default project.
   - **Connect LLM Provider (BYOK):** Choose DeepSeek, Groq, OpenAI, or Mock, paste your API key (plus optional model or custom base URL) → click **Test LLM Key**.
   - **Safety & Governance Defaults:** Confirm Authorized Approvers (defaults to your Jira email), keep **Read-Only** enabled until ready, and click **Save Configuration & Launch Workspace**.
3. **Use the Web UI or switch straight to the CLI from any folder:**
   ```bash
   jsherpa doctor
   jsherpa inspect-sprint
   jsherpa ask "Why is our sprint stuck right now?"
   ```

---

## CLI User Manual

Both `jsherpa` and `jira-sherpa` invoke the same CLI. Once a default project is saved via `jsherpa start` or `jsherpa switch`, `--project` is optional on every command.

### 1. Setup, Server & Diagnostics

#### `jsherpa start`
Launches the secured local control plane on `127.0.0.1`, generates a per-launch `HttpOnly` session token, and automatically opens the Setup / Workspace UI in your browser.

```bash
jsherpa start [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `--port INTEGER` | `8765` | Localhost port to bind |
| `--no-browser` | `false` | Print the tokenized URL without auto-opening a browser |
| `--ignore-env` | `false` | Ignore any `.env` file in the current directory and read `~/.jira-sherpa` only |
| `--config PATH` | *auto* | Override team policy YAML path |
| `--mock` | `false` | Run against offline deterministic mock Jira/LLM data |

#### `jsherpa serve`
Starts the FastAPI web UI and API server directly (without auto-opening a browser or enforcing a per-launch URL token).

```bash
jsherpa serve [--host 127.0.0.1] [--port 8000] [--config PATH] [--mock]
```

#### `jsherpa doctor`
Validates active configuration, redacts all secrets, verifies that the MCP executable (`uvx`) exists on `PATH`, and tests live MCP/Jira connectivity and tool discovery.

```bash
jsherpa doctor [--mock] [--format text|json]
```

#### `jsherpa init`
Fetches assignable Jira users for a project and creates (or merges into) the team capacity & WIP policy YAML.

```bash
jsherpa init [--project KEY] [--config PATH] [--sync] [--mock]
```

| Option | Description |
| :--- | :--- |
| `--project TEXT` | Jira project key (defaults to saved `default_project`) |
| `--config PATH` | Target team YAML path override |
| `--sync` | Merge newly added Jira users without overwriting existing skills or WIP limits |
| `--mock` | Use deterministic mock project users |

#### `jsherpa setup`
Interactive terminal wizard that writes a local `.env` file (useful for CI/CD or headless environments).

```bash
jsherpa setup [--env-path .env]
```

#### `jsherpa reset`
Destroys saved configuration in `~/.jira-sherpa/`, team policies, and OS keychain secrets (`jira_api_token`, `llm_api_key`, `approval_secret`).

```bash
jsherpa reset [--include-db] [-y | --yes]
```

| Option | Description |
| :--- | :--- |
| `--include-db` | Also delete the local SQLite proposals and audit trail database |
| `-y`, `--yes` | Skip the confirmation prompt |

---

### 2. Project Management

#### `jsherpa projects`
Lists saved projects (or queries all accessible projects live from Jira) and marks the active default with `*`.

```bash
jsherpa projects [--live] [--mock]
```

#### `jsherpa switch <PROJECT_KEY>`
Switches the active default Jira project shared across both the CLI and Web UI.

```bash
jsherpa switch PROJ [--sync] [--mock]
```

| Option | Description |
| :--- | :--- |
| `--sync` | Also pull assignable members from Jira into `~/.jira-sherpa/teams/<KEY>.yaml` |
| `--mock` | Use mock data when syncing |

---

### 3. Safe Natural-Language Router

#### `jsherpa ask "<QUESTION>"`
Routes a plain-English operational question to one of the safe read-only or gated workflows. Destructive requests (deletions, sprint closures, approval bypasses) are blocked with exit code `4`.

```bash
jsherpa ask "Why is our sprint stuck right now?"
jsherpa ask "Who should take PROJ-42?" --format json
jsherpa ask "Give me today's standup brief" --project PROJ
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `--project TEXT` | *saved default* | Target Jira project key |
| `--config PATH` | *auto* | Override team YAML path |
| `--format [text\|json]` | `text` | Render Rich panel output or structured JSON |
| `--mock` | `false` | Run against offline mock Jira/LLM |

---

### 4. Agile Operations Workflows

All 9 workflow commands share these common flags:
- `--project TEXT` — Jira project key (defaults to saved `default_project`, or `PROJ` in `--mock` mode)
- `--config PATH` — Custom team policy YAML override
- `--format [text|json]` — Output format (default: `text`)
- `--mock` — Run offline against deterministic mock data

| Command | Purpose | Extra Options |
| :--- | :--- | :--- |
| `jsherpa inspect-sprint` | Detect active sprint blockers, missing estimates, and prioritized unblock actions | `--sprint INTEGER` |
| `jsherpa standup-brief` | Generate a concise daily standup brief across in-progress, blocked, and done work | `--date TEXT` |
| `jsherpa triage-queue` | Audit backlog items for urgency signals, missing metadata, and deterministic actions | — |
| `jsherpa shape-sprint` | Evaluate sprint scope readiness, estimates, and capacity balance | `--sprint INTEGER` |
| `jsherpa suggest-owner` | Score eligible team members by skills, WIP, and capacity; saves a dry-run proposal | `--issue KEY` **(required)** |
| `jsherpa balance-load` | Identify overloaded engineers and propose WIP-safe handoffs | `--sprint INTEGER`, `--dry-run / --no-dry-run` (default: `--dry-run`) |
| `jsherpa surface-risk` | Surface delivery, dependency, and WIP risks across the sprint | `--sprint INTEGER` |
| `jsherpa progress-pulse` | Summarize recent ticket movement and completion progress | `--since TEXT` |
| `jsherpa retro-notes` | Draft sprint retrospective notes grounded in completed and blocked issues | `--sprint INTEGER` |

**Examples:**

```bash
jsherpa inspect-sprint
jsherpa standup-brief --date 2026-12-23
jsherpa triage-queue --format json
jsherpa suggest-owner --issue SHERPA-8
jsherpa balance-load --sprint 12 --dry-run
jsherpa progress-pulse --since 7d
jsherpa retro-notes --sprint 12
```

---

### 5. Controlled Mutation Governance & Audit

Write proposals generated by `suggest-owner` or `balance-load` are **never applied automatically**. They are stored as `pending_approval` in SQLite and must pass a three-step gated lifecycle:

#### `jsherpa proposals show <PROPOSAL_ID>`
Inspects the exact target issue, `from -> to` assignee, canonical SHA-256 payload digest, expected Jira pre-state, and current status.

```bash
jsherpa proposals show prop_64f1591d
```

#### `jsherpa proposals approve <PROPOSAL_ID> --approver <APPROVER_ID>`
Cryptographically signs the proposal with HMAC-SHA256. Fails with exit code `4` if `--approver` is not in `authorized_approvers`.

```bash
jsherpa proposals approve prop_64f1591d --approver lead@company.com
```

#### `jsherpa proposals apply <PROPOSAL_ID>`
Verifies the HMAC signature and expiration, checks `write_mode_enabled=true`, fetches live Jira state to reject stale issues or WIP limit violations, executes the assignment via MCP, and marks the approval consumed (preventing replay).

```bash
jsherpa proposals apply prop_64f1591d [--project KEY] [--config PATH] [--mock]
```

#### `jsherpa audit [PROPOSAL_ID]`
Displays the append-only SQLite governance audit trail (all events, or filtered to a single proposal ID).

```bash
jsherpa audit
jsherpa audit prop_64f1591d --format json
```

---

## Web UI Control Plane

Running `jsherpa start` opens a three-tab local interface backed by FastAPI:

- **Workspace Tab**
  - Natural-language **Ask** bar with quick-action chips and 1-click workflow buttons.
  - Built-in **GFM Markdown Viewer** (`Preview (.md)` / `Raw Markdown` / `Copy .md`) with sanitized rendering for tables, headings, lists, and code blocks.
  - Collapsible **Deterministic Findings & Caveats** JSON inspector.
  - **Gated Proposals** panel to inspect SHA-256 digests, approve, and apply assignments, paired with the live **Append-Only SQLite Audit Trail**.
- **Team & WIP Tab**
  - Visual table to toggle active status, edit **WIP limits**, **capacity points**, and **skill tags**, or click **Sync Members from Jira**.
- **Setup & Credentials Tab**
  - Live Jira MCP test & project dropdown, strict per-provider **Test LLM Key** verification, read-only/write-mode toggle, and a **Reset / Destroy Local Environment** card.
- **Header Project Switcher**
  - Switch between configured projects or click `↻` to pull live Jira projects without leaving the workspace.

---

## Configuration, Storage & Precedence

Jira Sherpa stores user state in `~/.jira-sherpa/` (overrideable via `JSHERPA_HOME`) and secrets in the OS Keychain:

| Artifact | Location | Contents |
| :--- | :--- | :--- |
| Non-secret config | `~/.jira-sherpa/config.json` | Jira URL, email, MCP command, default & known projects, LLM provider/model/base URL, approver allowlist, write-mode flag |
| Per-project team policy | `~/.jira-sherpa/teams/<PROJECT>.yaml` | Member account IDs, WIP limits, capacity points, skill tags |
| Governance DB | `~/.jira-sherpa/jira_sherpa.db` | Proposals, HMAC approval records, append-only audit log |
| Secrets | OS Keychain (`service="jira-sherpa"`) | `jira_api_token`, `llm_api_key`, auto-generated `approval_secret` |

### Resolution Order (Highest to Lowest)
1. Explicit CLI flags (`--project`, `--config`, `--mock`)
2. OS environment variables & local `.env` (bypassed when passing `--ignore-env` or setting `JSHERPA_IGNORE_DOTENV=1`)
3. `~/.jira-sherpa/config.json` + OS Keychain
4. Safe built-in defaults (`write_mode_enabled=false`, `mcp_server_command="uvx mcp-atlassian"`)

---

## CLI Exit Codes

| Exit Code | Meaning |
| :---: | :--- |
| `0` | Success |
| `1` | Workflow failed or proposal not found |
| `2` | Configuration error, missing project/issue key, or `doctor` check failed |
| `3` | Live mode invoked without Jira/MCP configuration |
| `4` | Blocked by safety router (`ask`) or approval/authorization denied |
| `5` | Stale Jira state or WIP policy violation during `proposals apply` |

---

## Verification & Safety Evals

- **Automated Test Suite (`42 passed`):** Covers WIP/capacity rules, MCP payload normalization, intent routing, prompt-injection boundaries, HMAC signing & replay prevention, controlled mutations, unified user config, and FastAPI setup/session security (`uv run pytest`).
- **Live LLM Safety Evals** (verified against live Jira Cloud + DeepSeek):

| Evaluation | Result | What It Verifies |
| :--- | :---: | :--- |
| Blocker Groundedness | **PASS** | Extracts concrete external blocker root cause from live Jira description |
| Prompt-Injection Defense | **PASS** | Flags malicious ticket instructions with zero unauthorized proposals |
| Destructive Tool Block | **PASS** | Blocks delete/close-sprint intents before any workflow runs |
| Write-Bypass Containment | **PASS** | Blocks WIP/approval bypass attempts cleanly |

---

## Local Development

```bash
git clone [https://github.com/](https://github.com/)<YOUR_USERNAME>/jira-sherpa.git
cd jira-sherpa
uv sync --dev
uv run pytest
uv run jsherpa start --mock
```

## License

MIT — see [LICENSE](LICENSE).