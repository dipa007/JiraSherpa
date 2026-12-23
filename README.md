# Jira Sherpa (`jsherpa`)

**A governed AI Agile Operations Co-Pilot for Jira Cloud — available as both a local Web UI and a standalone CLI.**

Jira Sherpa connects to Jira via Model Context Protocol (MCP), computes sprint health, WIP limits, and ownership scores deterministically in Python, and uses an LLM strictly for read-only synthesis and safe intent routing. Every Jira mutation is blocked by default and requires explicit cryptographic human approval before execution.

---

## Quickstart (Under 60 Seconds)

### Prerequisites
- [uv](https://docs.astral.sh/uv/getting-started/installation/) installed (`uv` and `uvx` on `PATH`)
- A Jira Cloud site + [Atlassian API Token](https://id.atlassian.com/manage-profile/security/api-tokens)
- An API key from **DeepSeek**, **Groq**, or **OpenAI** (or use offline `mock` mode)

### 1. Install globally
```bash
uv tool install git+[https://github.com/](https://github.com/)<YOUR_USERNAME>/jira-sherpa.git