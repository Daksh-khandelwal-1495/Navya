# Navya: Local-first desktop computer-use agent

A Windows-first, local-first desktop agent inspired by modern computer-use assistants. Navya accepts a text instruction, plans a bounded sequence of actions, operates approved desktop/browser tools, observes outcomes, and reports what happened.

**This is an independent implementation.** It does not use OpenAI's private Skydive code, models, protocols, or branding. It reproduces a subset of the user-facing interaction pattern with public libraries and explicitly scoped permissions.

## Product principles

1. User remains in control: visible activity, pause/stop, and approval before consequential actions.
2. Prefer deterministic interfaces: APIs, browser DOM/accessibility, and OS accessibility trees before pixel coordinates.
3. Local-first: keep screenshots and task data local by default; cloud inference is an opt-in adapter.
4. Least privilege: no administrator mode, no unrestricted shell, no arbitrary network or filesystem access.
5. Verify every meaningful action: observe the result and recover or stop rather than assuming success.

## MVP scope

- Windows 10/11, Python 3.11+.
- Text command interface.
- Screenshot capture and preview.
- Allowlisted desktop actions (open app, click/type/hotkey within a controlled session).
- Browser automation through Playwright.
- Structured model planning through a provider interface; deterministic mock planner for tests.
- Human approval for destructive, external, financial, or identity-sensitive actions.
- Action log, task state, emergency stop.

Voice, continuous streaming video, visual overlays, arbitrary application coverage, and unattended long-running autonomy are explicitly out of MVP scope.

## Quick start

See `docs/IMPLEMENTATION_PLAN.md` and `docs/CODEX_START_PROMPT.md`.

Create a virtual environment and install dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest
```

Run:

```powershell
python -m navya
```

The initial app should start in **dry-run mode**. Do not enable real computer actions until the safety checks and tests pass.

## Documentation

- `docs/PRD.md`: product requirements and acceptance criteria.
- `docs/ARCHITECTURE.md`: components, data flow, interfaces.
- `docs/IMPLEMENTATION_PLAN.md`: phased build plan.
- `docs/SECURITY.md`: threat model and mandatory controls.
- `docs/ACCEPTANCE_TESTS.md`: MVP test cases.
- `docs/CODEX_START_PROMPT.md`: paste into Codex to begin implementation.
