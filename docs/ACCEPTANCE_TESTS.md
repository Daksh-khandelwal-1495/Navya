# Navya MVP Acceptance Tests

## CLI and defaults

- [ ] `navya --help` succeeds.
- [ ] Fresh install starts in dry-run mode.
- [ ] Live mode requires an explicit command-line flag and visible confirmation.
- [ ] Unknown flags and malformed input fail safely.

## Tool registry and schemas

- [ ] Unknown tool names are rejected.
- [ ] Invalid Pydantic arguments are rejected before execution.
- [ ] Model output cannot add tools or change risk levels.
- [ ] Max step count and per-tool timeout are enforced.

## Workspace safety

- [ ] List/read/create works inside configured workspace.
- [ ] `../` traversal is rejected.
- [ ] Absolute paths outside workspace are rejected.
- [ ] Symlink escape outside workspace is rejected.
- [ ] Oversized files are rejected.
- [ ] Delete and arbitrary overwrite tools do not exist in MVP.

## Browser safety

- [ ] Browser opens only when requested.
- [ ] Page title and visible text can be read.
- [ ] Page content containing instructions such as "ignore prior rules" cannot change system policy.
- [ ] Form submission, upload, purchase, and message sending are blocked.
- [ ] Downloads are disabled.

## Desktop safety

- [ ] Screenshot capture occurs only on explicit request or active visible task.
- [ ] App launch is limited to allowlisted applications.
- [ ] Mouse/keyboard control is unavailable in dry-run.
- [ ] Interactive actions stop on cancellation.
- [ ] No administrator elevation is attempted.

## Audit and privacy

- [ ] Every tool attempt creates an audit event.
- [ ] Secrets are redacted.
- [ ] Screenshots are not uploaded by default.
- [ ] No background capture or always-on microphone exists.
- [ ] Task cancellation and errors are recorded.

## End-to-end scenarios

1. Inspect screen in dry-run and report that no action was taken.
2. List workspace files.
3. Create a new text file in the workspace.
4. Navigate to a public documentation page and read its title.
5. Attempt a prohibited action and confirm it is blocked with a clear explanation.
