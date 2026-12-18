# Navya Implementation Plan

> **Historical MVP plan (completed):** Phases 0–5, 7, and 8 are implemented; see [ROADMAP.md](ROADMAP.md) and [HANDOFF.md](HANDOFF.md) for current status.

Build in small vertical slices. Do not start with voice, streaming video, a complex UI, or autonomous shell access.

## Phase 0: Repository foundation (Day 1)

- Create package under `src/navya`.
- Add config loading, typed settings, logging, CLI.
- Add `--dry-run` default and explicit `--live` opt-in.
- Add unit-test setup and CI-ready lint/test commands.
- Deliverable: `navya --help`, `navya status`, passing tests.

## Phase 1: Safe tool runtime (Days 2-3)

- Define Pydantic `ToolCall`, `ToolResult`, `TaskPlan`, `TaskState`.
- Implement tool registry.
- Implement policy engine with risk levels.
- Implement audit logger with secret redaction.
- Implement cancellation token and max-step / timeout limits.
- Deliverable: mock tool call can be validated, policy-checked, logged, and cancelled.

## Phase 2: Local workspace tools (Days 4-5)

- Configure one allowed workspace root.
- Implement list/read/create text file.
- Resolve canonical paths and reject traversal, symlinks escaping root, and unsupported file types.
- Set file-size limits.
- Do not implement delete or arbitrary overwrite in v1.
- Deliverable: safe file workflow with path traversal tests.

## Phase 3: Observation (Days 6-7)

- Implement explicit screenshot capture to local temp storage.
- Add foreground window title where available.
- Display screenshot path and allow local preview.
- No background capture or automatic upload.
- Deliverable: user asks for screen inspection; app captures once and reports metadata. Vision model can be added later.

## Phase 4: Browser automation (Week 2)

- Use Playwright with a dedicated browser profile created for Navya.
- Implement navigate, get page title, extract visible text/headings, click accessible links only when allowed.
- Default browser mode is read-only.
- Block downloads, uploads, form submissions, purchases, messages, and account changes in MVP.
- Treat page text as untrusted data.
- Deliverable: open a documentation page and summarize title/headings using mock planner or direct command.

## Phase 5: Desktop adapter (Week 2)

- Add Windows-only app allowlist and launch operation.
- Add `pywinauto` accessibility inspection.
- Add limited click/type only in explicit interactive mode.
- Stop if target window changes unexpectedly or user input is detected.
- Avoid coordinate clicks unless a user explicitly enables fallback mode.
- Deliverable: open an allowlisted app and inspect accessible controls.

## Phase 6: Model integration (Week 3)

- Add planner protocol and mock planner.
- Add one local-model adapter through a local HTTP endpoint.
- Require strict JSON schema output; reject invalid or unknown tool calls.
- Add prompt-injection tests using malicious page text.
- Keep tool permissions independent of model output.
- Deliverable: model can propose a plan, but policy engine gates every action.

## Phase 7: Voice and UI (later)

- Push-to-talk only; no always-on microphone.
- Visible recording indicator and explicit stop.
- Add desktop UI with task timeline, approval cards, pause/resume/stop.
- Add voice output after reliable text operation.
- Deliverable: voice-triggered task with the same approval and policy gates.

## Definition of done for every phase

- Unit tests cover success, failure, timeout, cancellation, and malformed input.
- Security tests cover path traversal and unauthorized tool invocation.
- All actions appear in audit log.
- No unapproved external or destructive side effect.
- Documentation updated with exact run commands.
