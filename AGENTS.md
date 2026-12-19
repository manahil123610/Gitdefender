# Gitdefender: multi-agent PR risk analysis
Stack: Python 3.11+, LangGraph, Pydantic, Streamlit, bandit, pytest.
LLM: llm.py, OpenAI-compatible, reads LLM_BASE_URL, LLM_API_KEY, MODEL_NAME from .env.
Agents, one file each:
- repo_agent.py: fetch PR diff and changed files (GitHub API for a PR URL, or a local .diff file).
- review_agent.py: LLM reviews the diff, returns findings as JSON.
- security_agent.py: runs bandit on changed files, LLM labels each hit real or false positive with confidence 0 to 1.
- testing_agent.py: runs pytest in a target folder with a 60 second timeout.
- risk_agent.py: score 0 to 100 from finding severity, touches auth or payment files, no tests changed, diff size. Returns a breakdown.
- report_agent.py: Markdown report.
Graph (graph.py, LangGraph): repo, then review + security + testing in parallel, then risk. Feedback loop: if any finding has confidence below 0.6 and recheck_count is under 1, risk sends control back to security. Then report. Every agent appends an event (agent, tool, duration, summary) to state.trace.
Shared state: state.py, Pydantic model GitState.
UI: app.py, Streamlit. Left: changed files with findings. Right: agent trace table and risk score with breakdown. Style: neutral flat design, monospace for code, one sans font, color only for severity, no emojis, no gradients, no glow, no purple, no marketing copy, no stat tiles, no cheerful wording.
Working rules: never ask me questions; run code after every change and fix errors; keep files small; no features beyond this spec; commit with git after each step; never read or print .env.
