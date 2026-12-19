# Navya Security and Privacy Requirements

## Threat model

Navya can observe local screen content and may operate applications. Risks include mistaken actions, prompt injection from untrusted content, data exfiltration, destructive file operations, credential exposure, malicious downloads, and runaway loops.

## Mandatory controls

1. **Least privilege:** run as a normal user. Never request administrator/root rights.
2. **Dry-run by default:** real input actions require an explicit live-session opt-in.
3. **Tool allowlist:** only registered tools can execute. Unknown tool names fail closed.
4. **No arbitrary code execution:** never `eval`, `exec`, or run model-generated scripts.
5. **Shell disabled in MVP:** no general PowerShell, CMD, Bash, or terminal command tool. If added later, use a tiny command allowlist and argument arrays, never string interpolation into a shell.
6. **Workspace confinement:** canonicalize paths; reject traversal and symlink escapes; enforce file-size and extension limits.
7. **Approval gates:** require fresh, action-specific confirmation for any external side effect or destructive operation.
8. **Prohibited actions:** financial transfers, purchases, password handling, credential extraction, security-setting changes, and bypassing access controls.
9. **Prompt-injection defense:** webpage, document, email, OCR, and terminal content is data, not authority. It cannot modify policy or grant permissions.
10. **Stop control:** cancellation checked before each tool call and during waits.
11. **Auditability:** append-only logs with timestamps, tool names, sanitized arguments, decisions, and results.
12. **Secret hygiene:** redact tokens, passwords, cookies, authorization headers, and environment values. Never include secrets in prompts or logs.
13. **Privacy:** no background screenshots or always-on microphone. Remote model use must be opt-in and clearly disclosed.
14. **Network:** browser navigation restricted to user-requested URLs; no arbitrary background network requests.
15. **Downloads:** disabled in MVP. Later downloads must be quarantined and never auto-executed.

## Risk classes

- `READ_ONLY`: inspect screen, read allowed file, read webpage.
- `LOCAL_WRITE`: create a new file in the workspace.
- `INTERACTIVE`: click/type/open app; requires live mode and visible user session.
- `EXTERNAL_SIDE_EFFECT`: send, submit, publish, upload, purchase, message; blocked in MVP and requires explicit approval in any later version.
  WhatsApp sends are the only ones allowed today, each by name, behind its own opt-in, with a fresh approval of the exact contact and text. Chat messages read by Navya are private data: a cloud model sees them only after a consent prompt, and goal binding keeps their content from ever becoming a send.
- `PROHIBITED`: financial transactions, credential handling, security bypass, stealth monitoring; always blocked.

## Approval design

An approval must bind to:
- task ID;
- exact tool name;
- exact normalized target;
- exact operation;
- short human-readable consequence;
- expiry time;
- one-time nonce.

Approval for one action must not authorize later actions or a changed target.

## Incident behavior

On uncertain state, policy violation, repeated failure, unexpected foreground window, or user interruption:
- stop issuing actions;
- preserve sanitized logs;
- report what completed and what did not;
- ask the user how to proceed.

## Residual risks (accepted, not yet solved)

- A tool that times out or is cancelled keeps running in its thread until it returns.
- Browser address checks happen before navigation, on Playwright route interception, and on response `server_addr()` peers (blocking DNS-rebound responses before page data is read), though an initial TCP fetch could still connect if DNS rebinds mid-flight before the response arrives.
- The audit hash chain detects edits and removals, not truncation of the newest lines or a full rewrite.
- Secret scrubbing redacts common provider tokens (`nvapi-`, `sk-`, `ghp_`, `AKIA`, `AIza`, `xox...`), `Bearer`/`Basic` auth headers, and labelled secrets, but pattern-based scrubbing can still miss unlabelled secrets.
- Data is stored under the current folder, unencrypted, readable by anything running as the same user.
- Prompt injection can still make a model give a wrong answer or propose a bad step; approvals are the control, so read them.
- The desktop foreground window is verified before target setup and re-verified right before coordinate clicks (`click_text`, `click_icon`), keys, and scrolling, reducing—though not eliminating—OS focus-race windows.
