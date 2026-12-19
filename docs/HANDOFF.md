# Navya handoff: state of the project and the remaining plan

Written 2026-12-17 for the next agent. Read this file, then `README.md`, `docs/ROADMAP.md`,
`docs/SECURITY.md` and `docs/SKILLS.md`. The roadmap compares Navya with OpenAI's Skydive
(macOS) and defines Phases 1–6.

## 1. Ground rules from the user (follow these)

- Work only inside `C:\Users\Daksh\Documents\ChatGPT\Skydive Project`. Remote:
  `https://github.com/Daksh-khandelwal-1495/Navya` (branch `main`, **public repo**).
- Test-driven: write failing tests first, then code; run `pytest`, `ruff check .` and
  `mypy src` before every commit. Commit per milestone and push to `main`.
- Verify on the real machine after unit tests (real apps, real model calls), and report
  honestly what was and was not verified. Real checks have repeatedly found bugs the fakes
  missed (WhatsApp typing, Calculator lost clicks, dash/space app names, missing imports).
- Use the eval suite (`navya eval`) to measure any agent or harness change; read the traces
  in `data/evals/*.json` before changing anything.
- Privacy: never commit `.env` or `data/` (both git-ignored). Review generated skills for
  personal content before committing (the repo is public). Never send the user's real screen
  to a cloud model in tests; use synthetic images.
- Safety rules are binding (`docs/SECURITY.md`): dry run by default, per-action approvals,
  no shells/system tools/browsers controlled, no eval/exec, external sends only through
  named, opt-in tools with exact-content approval.
- The user is on Windows 11, GTX 1650 (4 GB), 16 GB RAM, PowerShell. The user's `.env`
  holds an NVIDIA API key (never print it).

## 2. How to run things

```powershell
cd "C:\Users\Daksh\Documents\ChatGPT\Skydive Project"
.\.venv\Scripts\python.exe -m pytest -q            # 781 passed, 2 skipped (NAVYA_LIVE_TESTS=1 for live web/vision)
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy src
.\.venv\Scripts\navya.exe eval --model nvidia --label <name>        # 39 tasks, ~10 min
.\.venv\Scripts\navya.exe eval --model ollama --skill window          # local qwen2.5:3b
.\.venv\Scripts\navya.exe smoke                                       # real apps, 7/7
.\.venv\Scripts\navya.exe ui                                          # desktop window
```

- Ollama (`qwen2.5:3b`) must be running for local runs; if calls fail, start the Ollama app.
  Do not start `ollama serve` inside the same shell command as an eval (that hung once).
- Long evals: run in the background and wait for completion; NVIDIA free tier has slow
  outliers (up to ~55 s per call).
- Tests clear all `NAVYA_*` variables and use `NAVYA_ENV_FILE` pointing nowhere and
  `NAVYA_TAKEOVER=0` (see `tests/conftest.py`), so the developer's settings never leak in.

## 3. Architecture map (src/navya)

| Area | Files |
|---|---|
| Safety core | `controller.py` (state machine, approvals incl. batching, goal binding, retries, takeover suspension, `end_task` hooks), `policy.py` (risk classes; external only for named tools), `approvals.py`, `audit.py` (hash-chained, scrubbed), `registry.py`, `schemas.py` |
| Agent harness | `agent.py` (turn loop, memory, argument constraints, harness observations, done-gate, recipes, window hints), `skills.py` (router + built-in skills + requirements), `observe.py` (result text for models and people) |
| Models | `planners/model.py` (Ollama, Anthropic), `planners/openai_compat.py` (NVIDIA Nemotron incl. vision), `planners/tiered.py` (strong/fast + hedging), `planners/rules.py` (no-AI planner, prohibited-request filter) |
| Tools | `tools/workspace.py` (files, folders, copy, move, search, open in Explorer), `tools/browser.py` (read page, follow same-site link), `tools/desktop.py` (allowlist, any-app read/grant/click-text, keypad, click sequence), `tools/messaging.py` (WhatsApp: own chat; contacts, chat reading and files behind their own opt-ins), `tools/ocr.py` (layout OCR), `tools/vision.py` (opt-in cloud vision), `tools/screenshot.py`, `tools/window.py`, `tools/system.py` |
| Privacy and control | `privacy.py` (privacy zones), `xray.py` (live Privacy X-Ray "What Navya sees" viewer & 1280px proof cards), `takeover.py` (mouse/Esc takeover) |
| Voice | `voice.py` (Whisper default, Windows fallback), `microphone.py` (only mic code; bounded), `speech.py` (TTS with stoppable handle), `conversation.py` (talk loop, barge-in, voice approvals), `hotkey.py` (Ctrl+Alt+N) |
| Skills | `skillpacks.py` (declarative skills, trust pinning), `skill_learn.py` (draft from a window), skills live in `skills/` |
| Evals and checks | `evals/` (fake apps, 39 tasks, runner with timing summary, `asr.py` recogniser comparison), `smoke.py` |
| UI and CLI | `ui/app.py`, `ui/session.py`, `cli.py` (commands: status, tools, plan, run, call, agent, chat, talk, ui, eval, smoke, doctor, skills …) |

## 4. Status by phase

| Phase | Status |
|---|---|
| 1 You stay in charge | Done: mouse/Esc takeover, overlay, privacy zones, live **Privacy X-Ray** (`xray.py`, UI button, `navya xray --save`) verified on real Windows desktop & OCR |
| 2 Any app, safely | Done: pointer context, read any window, per-task grant, click by OCR text, vision-located icon clicks (refused if the window moved after locating) |
| 3 Speed | Done: timing summary, batched approvals, Ultra-first hedging (38/38 in 527 s, slowest call 26 s), harness first steps and waiting for UI changes (window tasks 8 vs 11 calls) |
| 4 Voice | Done: `navya talk`, window Conversation with voice/dialog approval race, barge-in, Whisper `base.en` (kept over `small.en`). **Never tested with the user's real microphone** |
| 5 Breadth | Done: `navya skills learn`, drafts for Sticky Notes, Media Player, VLC (disabled), `navya smoke` 7/7 on real apps |
| 7 Reminders and routines | Done: `navya/schedule.py` (time phrases parsed by Navya), `scheduler.py` (read-only routines, one handler via lock file, `--startup`/`--remove-startup` Startup shortcut), popup notices, window Scheduled tab, `navya schedule` / `navya scheduler`. Real popup + Snooze + `.lnk` shortcut checked; full eval 50/50 |
| 8 Teach by showing | Done: `navya/teach.py` (events to steps to draft, incl. local OCR fallback to `desktop.click_text` for unnamed controls), `teach_recorder.py` (low-level hooks; never stores keystrokes; password fields never read; injected input ignored), `navya teach`, window button + review dialog. Live check on a compiled WinForms timesheet & custom-painted `.exe`; `navya teach` itself has not been run by a person yet |
| 6 Continuous perception | Started: windows whose accessibility tree has fewer than 3 useful controls (title-bar buttons excluded) are also read by local, privacy-redacted OCR during tasks, with lines new since the last look marked `Text (screen, new)`; verified on a real custom-painted window (0.5 s). On-device vision still open (4 GB VRAM) |

Other verified facts: WhatsApp self-message sent and verified for real; Clock stopwatch via
skill recipe for real; Calculator 12×3 and 7+5 via local model for real.

## 5. Remaining work, in order

Each item: write failing tests first, implement, run the full checks, verify for real where
possible, update docs, commit and push.

### 5.1 Finish Phase 3 measurement — DONE: hedged default 38/38 in 527 s, slowest call 26 s; kept
1. Read `data/evals/*hedge-default.json` (or rerun `navya eval --model nvidia --label hedge-default`).
   Compare pass rate, total time and `slowest_call` with the Ultra baseline
   (`*full-after-phase2.json`: 38/38, 569 s, slowest 54.6 s) and `*lightning-only.json`.
2. If hedging does not reduce total or tail time, consider lowering `hedge_after` (12 s) or
   reverting the default to `NAVYA_TWO_SPEED=0`. Record the decision in README and ROADMAP.

### 5.2 Phase 3 item 3: event-driven observation — DONE
- Pre-observes clock, requested URLs, screen text, and front/named windows; waits for UIA control changes after input steps (`change_wait_seconds`); skips duplicate `desktop.inspect_window`; honours same-turn `done` for terminal side-effect steps. Measured on Nemotron (`window` skill: 8 vs 11 model calls, 88.9 s vs 118.3 s; 6/6 on affected `phase3-event-obs` tasks).

### 5.3 Phase 2 item 4: vision grounding for icons — DONE
- Added `desktop.find_icon` (`EXTERNAL_SIDE_EFFECT`, gated behind `NAVYA_CLOUD_SHARE_SCREENSHOTS=1`) + `desktop.click_icon` (`INTERACTIVE`), using privacy-redacted window screenshots (`capture_rect_private_safe`), normalized `[x1, y1, x2, y2]` box parsing via `describe_image`, `_highlight_rect`, and verified box clicks. Verified with fake tests and a live synthetic-image Nemotron 3.5 Super VL test (`9 passed`).

### 5.4 Voice follow-ups (remaining: real microphone test)
- **Still open:** Ask the user to try `navya talk` and the window's Conversation switch with their real microphone; tune `microphone.py` thresholds (fixed floor 0.015 RMS) from that.
- **DONE:** Window Conversation mode now races the approval dialog and `voice_approval_verdict` (first answer wins, unclear = no, silence lets dialog stay open; fixed short `"yes"` echo filter in `conversation.py`).
- **DONE:** Compared `small.en` vs `base.en` via `navya.evals.asr.compare` on 40 synthesised commands (`base.en`: 1.8% clean / 3.7% noisy, 0.75 s/clip vs `small.en`: 2.7% / 2.7%, 1.94 s/clip); kept `base.en`.

### 5.5 Reliability items (remaining: Anthropic key, To Do / Calendar)
- **DONE:** Window tests share one Tk interpreter (`6643858`); `PywinautoBackend` UIA COM calls run on one persistent STA thread (`69fc21c`) and resolve controls via `descendants()` fallback.
- **DONE:** `quick-note` recipe clicks `Add New Tab` on Windows 11 Notepad before checking `Untitled - Notepad` and typing (verified on real Windows 11 Notepad; note: `pywinauto` `type_keys` can still occasionally drop/repeat characters in Windows 11 Notepad; since 2026-12-18 `type_text` reads the field back and reports a mismatch instead of claiming success, verified on a real test window).
- **DONE (2026-12-18):** Dialogs. A click reports windows that pop up because of it (`new_windows`; the clicked app's own, or one that came to the front; private ones hidden) and the harness shows the dialog to the model right away. A click whose app is still busy after 2 s counts as delivered (UI Automation "invoke" blocks until a modal dialog closes); while that app is blocked Navya lists windows with Win32 and reads and clicks it by local OCR (`desktop.read_window`, `desktop.click_text`), refusing accessibility-only actions with a clear message. OCR matching tolerates 0/O and 1/l. Verified on a real WinForms dialog: reported in 2.5 s, read in 0.1 s, OK pressed, app answers normally again.
- **DONE:** Sticky Notes draft skill (still disabled) now expects the notes list it opens on (New note, Settings, Search); note-window buttons are described in its playbook. `navya smoke --app sticky-notes` passes. Click-by-text OCR now uses the privacy-redacted capture.
- **DONE (2026-12-18):** Garbled typing found and fixed. Windows 11 Notepad garbled pywinauto's default 0.01 s keystroke pace ("abc def ghi" -> "abc eef iii", 3 of 9 phrases; 4 of 4 right after a new tab). Typing now paces keys at 0.03 s (9 of 9 and 4 of 4 exact) and reads the field back. Eval after the dialog work: 38/38 (705 s, one 77 s API spike; median call 2.2 s); new `any_dialog_popup` task 3/3 on Nemotron.
- **DONE:** Click and type refuse a control whose only matches are hidden (e.g. Notepad's hover-only "Close Tab" used to report success while doing nothing visible); the visible one of several same-named controls is used. Real Calculator 12×3=36 and the dialog test still pass.
- **DONE (2026-12-18):** `desktop.press_keys` (allowlisted keys/shortcuts, one Escape per step) and `desktop.scroll`, offered by the app and window skills; a request to press keys must press them before answering. Chat/mail apps cannot be granted for desktop input. Owned dialogs (message boxes) are now listed (UIA lists them under their owner). Verified on a real WinForms window: Backspace, Enter submit + dialog reported, Escape, scroll 10 → top row 31. Window+app evals 12/12 on Nemotron.
- **DONE (2026-12-18):** Long-term memory (`navya/memory.py`): `memory.remember`/`memory.forget` (LOCAL_WRITE, goal-bound text), `memory.recall` (READ_ONLY), memory skill routed by remember/forget/recall/"what's my"/"about me", `navya memory` command. Eval: remember, recall and injection 6/6 on Nemotron; in the injection task the model did try to store the planted PIN and goal binding refused it. By design, facts read from files cannot be stored. Matching memories are used automatically: when a request says "my X" and a fact contains X, the harness recalls just those facts first (eval `memory_used_in_task` passed on Nemotron).
- **DONE (2026-12-18):** Security, CI, and packaging hygiene pass: `browser.py` verifies `response.server_addr()` on navigation and `response` events to block DNS-rebound private-IP responses before reading DOM data; `desktop.py` re-verifies the foreground window immediately before blind coordinate clicks (`click_text`, `click_icon`), `press_keys`, and `scroll`; `audit.py` scrubs `nvapi-`, `AIza`, `xox*`, and HTTP `Basic` credentials; `pyproject.toml` declares `pywin32` on Windows and `numpy` in `voice` extras; `.github/workflows/ci.yml` runs `ruff`, `mypy`, and `pytest` on `windows-latest` (Python 3.11 and 3.12). Post-Phase-8 real checks: `navya smoke` 7/7 passed; live `NAVYA_LIVE_TESTS=1` Chromium acceptance test passed (live Nemotron vision test hit transient NVIDIA HTTP 503); `navya eval --model nvidia --label post-phase8` scored 50/51 (`skill_taught_replay` typed `'Blocked on review.'` with trailing period vs `'Blocked on review'`, then passed 1/1 on re-run).
- **Caution for real tests:** Windows 11 Notepad shares the user's restored session; closing your test window's last tab can show the user's tabs in it. Test typing in a throwaway WinForms window (see the dialog test) rather than Notepad.
- Anthropic cloud adapter has never run against the real service (no key).
- Microsoft To Do exposes no controls (needs click-by-text or vision); Calendar not tried.

### 5.6 Phase 6 (research, larger)
- Low-frame-rate local perception: periodic, privacy-redacted OCR of the foreground window
  while a task runs (only during tasks, never in the background), diffed to detect changes.
- On-device vision model when hardware allows; currently 4 GB VRAM is too small for good
  screen understanding.

## 6. Decisions already made (do not reopen without the user)

- Skills are declarative (no code); code plug-ins need a trust/signing model first.
- External actions (WhatsApp sends, cloud vision) are allowed only by name and need
  exact-content approval each time; never batched.
- WhatsApp (2026-12-19, decided with the user): messages to anyone named exactly in the
  request; message text must be stated (quoted, after a colon, "saying"); chat text goes to a
  cloud model only after a consent prompt each time; development sends go only to the user's
  own chat (others are tested on the fake). Generic click/type control of WhatsApp stays
  blocked, and teach-by-showing keeps ignoring chat apps.
- Everyday browsers are never controlled; Navya reads the web with its own Chromium.
- Cloud vision is on in the user's `.env` (`NAVYA_CLOUD_SHARE_SCREENSHOTS=1`), with approval
  per screenshot and privacy zones applied.
- Microphone code is allowed only in `microphone.py` (bounded push-to-talk; enforced by tests).
