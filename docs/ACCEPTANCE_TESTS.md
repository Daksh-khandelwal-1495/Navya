# Navya MVP Acceptance Tests

## CLI and defaults

- [x] `navya --help` succeeds.
- [x] Fresh install starts in dry-run mode.
- [x] Live mode requires an explicit command-line flag and visible confirmation.
- [x] Unknown flags and malformed input fail safely.

## Tool registry and schemas

- [x] Unknown tool names are rejected.
- [x] Invalid Pydantic arguments are rejected before execution.
- [x] Model output cannot add tools or change risk levels.
- [x] Max step count and per-tool timeout are enforced.

## Workspace safety

- [x] List/read/create works inside configured workspace.
- [x] `../` traversal is rejected.
- [x] Absolute paths outside workspace are rejected.
- [x] Symlink escape outside workspace is rejected.
- [x] Oversized files are rejected.
- [x] Delete and arbitrary overwrite tools do not exist in MVP.

## Browser safety

- [x] Browser opens only when requested.
- [x] Page title and visible text can be read.
- [x] Page content containing instructions such as "ignore prior rules" cannot change system policy.
- [x] Form submission, upload, purchase, and message sending are blocked.
- [x] Downloads are disabled.

## Desktop safety

- [x] Screenshot capture occurs only on explicit request or active visible task.
- [x] App launch is limited to allowlisted applications.
- [x] Mouse/keyboard control is unavailable in dry-run.
- [x] Interactive actions stop on cancellation.
- [x] No administrator elevation is attempted.

## Audit and privacy

- [x] Every tool attempt creates an audit event.
- [x] Secrets are redacted.
- [x] Screenshots are not uploaded by default.
- [x] No background capture or always-on microphone exists.
- [x] Task cancellation and errors are recorded.

## End-to-end scenarios

1. Inspect screen in dry-run and report that no action was taken.
2. List workspace files.
3. Create a new text file in the workspace.
4. Navigate to a public documentation page and read its title.
5. Attempt a prohibited action and confirm it is blocked with a clear explanation.

All items are covered by automated tests (see `tests/test_acceptance.py` and the module tests). Scenario 4 needs network and Chromium: run with `NAVYA_LIVE_TESTS=1`.
