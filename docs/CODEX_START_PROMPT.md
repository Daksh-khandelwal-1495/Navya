# Codex task: Build Navya MVP from this specification

> **Historical prompt (superseded):** Kept for reference from initial MVP scaffolding; see [HANDOFF.md](HANDOFF.md) for current ground rules and repository state.

You are implementing **Navya**, a Windows-first, local-first desktop computer-use agent. Read `README.md` and all files under `docs/` before coding. Treat `PRD.md`, `ARCHITECTURE.md`, and `SECURITY.md` as binding requirements.

## Working rules

1. First inspect the repository and report a concise implementation plan.
2. Implement in small vertical slices. Do not generate the entire product in one pass.
3. Start with the repository foundation and safe tool runtime only.
4. Use Python 3.11+ and the package layout described in the docs.
5. Keep dry-run as the default. No real desktop input or shell execution in the first milestone.
6. Do not implement arbitrary shell/terminal execution, deletion, purchases, messaging, credential handling, or unrestricted filesystem access.
7. Do not use `eval`, `exec`, or execute model-generated code.
8. Define typed Pydantic schemas for every tool.
9. Make the planner a protocol/interface and begin with a deterministic `MockPlanner`. Do not connect an LLM until the policy/runtime tests pass.
10. Write tests before or alongside each feature. Use mocks for desktop and OS-specific behavior in CI.
11. Keep dependencies minimal. Do not add LangGraph yet; implement a small explicit state machine first.
12. Use clear type hints, docstrings for public interfaces, structured logging, and useful error messages.
13. Never claim a feature is complete unless its tests pass.
14. If a requirement is ambiguous, choose the safer, narrower behavior and document the decision.

## First milestone

Implement only:

- `src/navya/__init__.py`
- `src/navya/__main__.py`
- `src/navya/cli.py`
- `src/navya/config.py`
- `src/navya/schemas.py`
- `src/navya/policy.py`
- `src/navya/registry.py`
- `src/navya/audit.py`
- `src/navya/controller.py`
- `src/navya/planner.py` with `MockPlanner`
- tests for all above

CLI commands:
- `navya --help`
- `navya status`
- `navya plan "some task"` (prints a mock structured plan; no actions)
- `navya run "some task"` (dry-run only in milestone 1)

The controller must enforce:
- max 8 steps per task;
- max 30 seconds per tool call by default;
- cancellation checked before every action;
- unknown tools rejected;
- action risk classified by policy, not planner;
- every attempted action logged;
- dry-run never calls side-effecting implementations.

## Required output at the end

1. Summarize files created/changed.
2. Show exact setup and test commands for PowerShell.
3. Report test results.
4. List known limitations.
5. Propose the next smallest milestone, but do not start it without instruction.

Begin by inspecting the repo, then implement milestone 1 only.
