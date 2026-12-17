# Navya Architecture

## 1. High-level design

```text
CLI / Desktop UI
      |
Task Controller  <---- cancellation / pause / approval
      |
Planner Interface (mock first; local/cloud model adapters later)
      |
Validated Plan (Pydantic)
      |
Policy Engine ---- Action Log
      |
Tool Registry
  |       |         |
Browser  Desktop   Workspace FS
Adapter  Adapter   Adapter
  |       |         |
Playwright / Windows UIA / scoped pathlib
      |
Observation + Verification
      |
Task Controller
```

## 2. Core modules

- `navya.cli`: command-line interface and visible session state.
- `navya.controller`: task lifecycle, step limits, pause/cancel, verification.
- `navya.planner`: provider-independent planning interface and mock planner.
- `navya.schemas`: Pydantic models for plans and tool arguments.
- `navya.policy`: risk classification, allowlists, approval requirements.
- `navya.registry`: explicit mapping of tool names to validated implementations.
- `navya.tools.screenshot`: explicit screenshot capture.
- `navya.tools.workspace`: workspace-confined list/read/create operations.
- `navya.tools.desktop`: allowlisted app launch and limited UI actions.
- `navya.tools.browser`: Playwright browser actions, read-only in MVP.
- `navya.audit`: structured JSONL action log with redaction.
- `navya.config`: paths, limits, feature flags, provider configuration.

## 3. Task lifecycle

States:

`CREATED -> PLANNED -> AWAITING_APPROVAL -> RUNNING -> VERIFYING -> COMPLETED`

Alternative terminal or suspended states:

`PAUSED`, `CANCELLED`, `FAILED`, `NEEDS_USER_INPUT`.

Every state transition should be explicit and unit tested. A task must not transition from `AWAITING_APPROVAL` to `RUNNING` without a valid approval token tied to that exact action.

## 4. Tool contract

Each tool must declare:

- stable tool name and description;
- Pydantic input schema;
- risk level (`READ_ONLY`, `LOCAL_WRITE`, `INTERACTIVE`, `EXTERNAL_SIDE_EFFECT`, `PROHIBITED`);
- timeout;
- whether approval is required;
- implementation function;
- verification strategy.

The model may request a tool by name, but the registry and policy engine decide whether it exists and is permitted. Never execute model-produced code.

## 5. Planner contract

Input:
- user goal;
- current application/screen summary when explicitly collected;
- available tool descriptions;
- prior task results (treated as untrusted observations).

Output:
- concise reasoning summary (not hidden chain-of-thought);
- ordered list of typed tool calls;
- expected outcome per step;
- risk classification request (policy engine independently determines final risk).

The planner must not output shell scripts or Python code for direct execution. It may only emit structured calls to registered tools.

## 6. Perception strategy

Use this priority order:

1. Native application APIs or direct data interfaces where appropriate.
2. Browser DOM and accessible roles/names via Playwright.
3. Windows UI Automation accessibility tree via `pywinauto`.
4. OCR / image analysis.
5. Coordinate-based mouse interaction as a last resort.

Screenshots are captured only on demand during active tasks. Do not stream or persist continuous screen video in MVP.

## 7. Model strategy

Define a `Planner` protocol and provider adapters. Start with `MockPlanner` so the entire runtime and safety system can be tested without model nondeterminism. Add an Ollama-compatible adapter after P0 tests pass. Add cloud inference only as an explicit opt-in, with a clear notice that task context/screenshots may leave the machine.

Do not hard-code a particular model name. At startup, validate configured model availability and show the selected provider.

## 8. Persistence

- SQLite for task metadata and preferences.
- JSONL for append-only action events.
- Screenshots stored separately and not retained by default after the task unless the user chooses to save them.
- Secrets loaded from environment variables or OS credential storage; never persisted in task logs.

## 9. Initial dependency guidance

Prefer a small dependency set:
- `pydantic` for schemas.
- `typer` and `rich` for CLI.
- `mss` and Pillow for explicit screenshots.
- `playwright` for browser automation.
- `pywinauto` for Windows accessibility.
- `pytest` for tests.
- `httpx` for optional local-model HTTP adapter.

Do not add LangGraph until the basic controller and tool lifecycle are implemented and tested. A small explicit state machine is easier to audit for the MVP.

## 10. Skills (plug-ins)

`navya.skills` routes each request to built-in skills; `navya.skillpacks` loads user skills
from `skills/<name>/skill.toml`. User skills are declarative: trigger phrases, a playbook,
a subset of existing tools, extra apps (added to the desktop allowlist with their window
owner rules) and recipes. The agent expands a recipe into ordinary tool calls, so every step
passes registry validation, policy, approval and audit. Skills load only when enabled, and
enabling pins a SHA-256 fingerprint of their files (`data/skills.json`). See `docs/SKILLS.md`.
