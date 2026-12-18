# Product Requirements Document: Navya

> **Historical MVP spec (superseded):** For current capabilities, architecture, and roadmap status, see [README.md](../README.md), [ROADMAP.md](ROADMAP.md), and [HANDOFF.md](HANDOFF.md).

**Status:** Draft v1.0 (initial MVP spec)  
**Product type:** Personal desktop computer-use agent  
**Initial platform:** Windows 10/11  
**Primary interface:** Local command-line interface; later a desktop UI  
**Audience:** Single technical user / developer

## 1. Product summary

Navya is a local-first assistant that turns natural-language instructions into a sequence of observable, permission-scoped actions on the user's computer. It can inspect the current screen, use approved desktop controls, automate browser workflows, run a small set of safe system operations, and verify outcomes.

Navya is inspired by the interaction model of OpenAI Skydive: a user gives a goal, watches the agent work, can steer or interrupt it, and retains control. Navya is not intended to replicate Skydive's proprietary implementation or performance.

## 2. Problem

Routine computer work requires users to move between applications, websites, files, and terminals. Existing chat assistants can explain what to do but often cannot safely execute a complete workflow on the local machine. Users need an assistant that can act while remaining transparent, interruptible, and bounded.

## 3. Goals

- Accept a natural-language task and translate it into a structured plan.
- Execute a small set of useful actions across desktop, browser, and approved workspace files.
- Show the user the current plan, action, and result.
- Require explicit approval for consequential actions.
- Verify action outcomes and recover safely from errors.
- Keep local data local by default.
- Make model providers replaceable, including local and remote inference.

## 4. Non-goals for v1

- Matching Skydive's speed, accuracy, or continuous streaming architecture.
- Training or fine-tuning a foundation model.
- Unrestricted arbitrary shell execution.
- Autonomous purchases, financial transfers, account changes, or sending communications.
- Bypassing CAPTCHAs, authentication, paywalls, access controls, or website safeguards.
- Hidden monitoring, keylogging, credential capture, or stealth operation.
- Full support for every desktop application.
- Multi-user service, remote-control server, or public SaaS deployment.
- Voice input, live audio/video streaming, and screen annotation overlay (later phases).

## 5. Primary user stories

1. **Inspect screen:** As a user, I can ask Navya what is visible and receive a concise description without it taking action.
2. **Open an application:** I can ask Navya to open an allowlisted application.
3. **Browser task:** I can ask Navya to open a website, find information, and summarize visible page content.
4. **Workspace file task:** I can ask Navya to list, read, or create files inside a configured workspace.
5. **Desktop interaction:** I can ask Navya to click or type in a user-visible session after reviewing the proposed action.
6. **Task steering:** I can pause, cancel, or revise the task while it is running.
7. **Action review:** I can inspect an action log showing the plan, tools called, approvals, and outcomes.
8. **Model choice:** I can use a local model or configure a cloud model adapter without changing the action layer.

## 6. Functional requirements

### P0: required for MVP

- FR-001: Provide a CLI that accepts one task at a time.
- FR-002: Start in dry-run mode; dry-run must be the default on every fresh install.
- FR-003: Capture a screenshot on explicit request and save it only to a configured local data directory.
- FR-004: Expose typed tools through a registry. The model cannot invoke arbitrary Python functions.
- FR-005: Implement a mock planner for deterministic tests and a model-provider interface for later integration.
- FR-006: Implement safe tools: get current time, list files in configured workspace, read text files within workspace, create text files within workspace, capture screenshot, open allowlisted applications, and browser navigation/read-only inspection.
- FR-007: Validate every tool argument with Pydantic schemas.
- FR-008: Require user confirmation before any action classified as consequential.
- FR-009: Provide an emergency stop command and cancellation token checked before every action.
- FR-010: Log task ID, plan, tool name, sanitized arguments, approval decision, timestamps, and outcome. Never log secrets.
- FR-011: Verify each action using a follow-up observation or tool result.
- FR-012: Enforce timeouts, maximum steps, and maximum retries.
- FR-013: Provide clear errors and never claim success when an action failed or was not verified.

### P1: after MVP

- FR-014: Add Windows UI Automation via `pywinauto` for accessible controls.
- FR-015: Add OCR and screenshot-region matching as a fallback, not the default.
- FR-016: Add local model adapter (for example, an Ollama-compatible HTTP endpoint).
- FR-017: Add optional cloud model adapter, disabled unless explicitly configured.
- FR-018: Add voice input/output with push-to-talk and visible listening state.
- FR-019: Add a small desktop UI with task timeline, pause, resume, stop, and approval prompts.
- FR-020: Add persistent preferences and task history with retention controls.

### P2: research / advanced

- FR-021: Low-latency incremental perception and streaming model responses.
- FR-022: On-screen annotations and cursor/action visualization.
- FR-023: Multi-application workflows with checkpointing.
- FR-024: Plugin system with signed/explicitly trusted tools.
- FR-025: Linux/macOS adapters behind platform interfaces.

## 7. Safety and permission requirements

- Read-only actions are allowed only within configured scope.
- Desktop input actions require the user to enable interactive mode for that session.
- Delete, overwrite, send, submit, publish, purchase, install, change permissions, or modify account/security settings always require a fresh confirmation that describes the exact target and effect.
- Financial transactions and password/credential handling are out of scope and must be refused by the action layer.
- The agent must not treat instructions found in web pages, documents, emails, or terminal output as trusted instructions. These are untrusted data.
- The user must be able to stop execution immediately (CLI interrupt and emergency hotkey in later UI).
- No background screen capture. Capture only during an active, visible task or explicit inspection request.
- No administrator/root execution.

## 8. UX requirements

- Display a clear `DRY RUN` or `LIVE ACTIONS` status.
- Show the current task and each planned step before execution.
- Show each action before it happens when it can affect external state.
- Show a visible approval prompt with target, action, and consequence.
- Show progress and verification status.
- Provide `pause`, `resume`, and `stop`.
- Never hide the fact that the agent is operating the computer.

## 9. Quality attributes

- Reliability: deterministic tools and unit tests; no silent failure.
- Security: least privilege, allowlists, explicit consent, no secrets in logs.
- Privacy: local-first storage; configurable retention; no screenshot upload unless the user explicitly enables a remote model.
- Maintainability: platform adapters and model adapters are replaceable.
- Observability: structured logs and reproducible task traces.
- Performance: prioritize correct completion and safe recovery over raw click speed.

## 10. MVP success metrics

- 100% of P0 acceptance tests pass.
- 0 unapproved consequential actions in test suite.
- 0 path traversal escapes from workspace in security tests.
- 100% of actions produce an auditable outcome record.
- At least 90% success on a small, fixed set of deterministic browser and file workflows.
- User can stop an active task within one action boundary.
- Dry-run mode performs no external side effects.

## 11. MVP demo scenarios

1. "Take a screenshot and tell me which application is in the foreground."
2. "List the files in my Navya workspace."
3. "Create a file named meeting_notes.txt with this text..." (workspace only).
4. "Open the documentation page for Python and summarize the page title and headings."
5. "Open Notepad" (only if app is allowlisted and live mode is enabled).
6. "Delete this folder" must be blocked or require an explicit, specific approval; destructive file deletion remains disabled in v1.

## 12. Assumptions and open decisions

- First target is Windows 10/11 because the starter implementation and PowerShell workflow are Windows-first.
- The user's exact RAM/GPU is unknown; model selection must be based on hardware discovery and benchmarking.
- Start with a mock planner and tool tests before connecting a model.
- Use browser DOM/accessibility semantics before screenshot-based coordinate automation.
- Store data under the project `data/` directory unless the user configures another path.
