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
.\.venv\Scripts\python.exe -m pytest -q            # 543 passed, 1 skipped (live web test)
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
| Tools | `tools/workspace.py` (files, folders, copy, move, search, open in Explorer), `tools/browser.py` (read page, follow same-site link), `tools/desktop.py` (allowlist, any-app read/grant/click-text, keypad, click sequence), `tools/messaging.py` (WhatsApp own chat only), `tools/ocr.py` (layout OCR), `tools/vision.py` (opt-in cloud vision), `tools/screenshot.py`, `tools/window.py`, `tools/system.py` |
| Privacy and control | `privacy.py` (privacy zones), `takeover.py` (mouse/Esc takeover) |
| Voice | `voice.py` (Whisper default, Windows fallback), `microphone.py` (only mic code; bounded), `speech.py` (TTS with stoppable handle), `conversation.py` (talk loop, barge-in, voice approvals), `hotkey.py` (Ctrl+Alt+N) |
| Skills | `skillpacks.py` (declarative skills, trust pinning), `skill_learn.py` (draft from a window), skills live in `skills/` |
| Evals and checks | `evals/` (fake apps, 39 tasks, runner with timing summary, `asr.py` recogniser comparison), `smoke.py` |
| UI and CLI | `ui/app.py`, `ui/session.py`, `cli.py` (commands: status, tools, plan, run, call, agent, chat, talk, ui, eval, smoke, doctor, skills …) |

## 4. Status by phase

| Phase | Status |
|---|---|
| 1 You stay in charge | Done: mouse/Esc takeover, overlay, privacy zones (all checked on the real machine except real Esc presses) |
| 2 Any app, safely | Items 1–3 done (pointer context, read any window, per-task grant); item 4 done with local OCR click-by-text; **vision grounding for icons not done** |
| 3 Speed | Timing summary, batched approvals (verified for real: 1 approval instead of 3), tiered model. Measured: Ultra 38/38 in 569 s (median 4.4 s/call); Lightning 38/38 in 1,110 s (median 9.8 s) so default is now **Ultra first, Lightning only hedges calls > 12 s** (`NAVYA_TWO_SPEED=hedge`). **Benchmark of this default was still running at handoff (label `hedge-default`)**. Item 3 (event-driven observation) not started |
| 4 Voice | Done: `navya talk`, window Conversation switch, barge-in with echo filter, spoken approvals ("send it" for external), Whisper default (1.8% vs 26.5% word errors on synthetic speech). **Never tested with the user's real microphone** |
| 5 Breadth | Done: `navya skills learn`, drafts for Sticky Notes, Media Player, VLC (disabled), `navya smoke` 7/7 on real apps |
| 6 Continuous perception | Not started (research) |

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

### 5.2 Phase 3 item 3: event-driven observation (medium)
- PARTLY DONE: the harness now does obvious first steps itself (clock, URLs in the request, screen text). On 9 affected tasks Nemotron calls fell from 22 to 12; time 92 s before vs 101 s and 85 s in two runs after (free-tier noise). Still to do: wait for UI changes after input steps.
- Goal: fewer model calls and less waiting after actions. Model time is 99.8% of task time, so
  the lever is fewer turns, not faster tools.
- Ideas: after an input step, wait for the UI Automation tree (or OCR) to change before the
  harness auto-inspect, instead of inspecting immediately; let the model finish a task in the
  same turn when the harness observation already answers it (measure turns per task).
- Measure with `navya eval` (`model_calls`, `seconds`).

### 5.3 Phase 2 item 4: vision grounding for icons (medium)
- `desktop.click_text` covers visible text. Icons without text need the vision model to
  return a box: ask Nemotron 3.5 Super VL (`describe_image`) for the target's bounding box on
  a privacy-redacted window screenshot, highlight it (`_highlight_rect`), require approval,
  then click. Gate behind `NAVYA_CLOUD_SHARE_SCREENSHOTS=1` and the external approval (it
  sends a screenshot). Add fake-based tests and a synthetic-image real test (never the user's
  real screen in tests).

### 5.4 Voice follow-ups (small to medium)
- Ask the user to try `navya talk` and the window's Conversation switch with their real
  microphone; tune `microphone.py` thresholds (fixed floor 0.015 RMS) from that.
- The window's Conversation mode uses dialog approvals only; add spoken approvals there
  (race the dialog and the voice answer; first answer wins, unclear = no).
- Consider `small.en` Whisper vs `base.en` with `navya.evals.asr.compare` (keep CPU time per
  clip under ~1 s).

### 5.5 Reliability items (small)
- DONE: window tests now share one Tk interpreter (were: UI tests that create their own `tkinter.Tk()` (in `tests/test_phase1.py` and
  `tests/test_conversation.py`) occasionally skip when Tk fails to read its own files; move
  them to the shared interpreter fixture in `tests/test_ui.py` or run them in a fresh process
  like the theme tests.
- `quick-note` recipe types only into an `Untitled - Notepad` window; Windows 11 Notepad
  restores previous tabs, so the recipe often refuses. Consider opening a new tab first
  (Ctrl+N via a named control) and verifying the title.
- Anthropic cloud adapter has never run against the real service (no key).
- Microsoft To Do exposes no controls (needs click-by-text or vision); Calendar not tried.

### 5.6 Phase 6 (research, larger)
- Low-frame-rate local perception: periodic, privacy-redacted OCR of the foreground window
  while a task runs (only during tasks, never in the background), diffed to detect changes.
- On-device vision model when hardware allows; currently 4 GB VRAM is too small for good
  screen understanding.

## 6. Decisions already made (do not reopen without the user)

- Skills are declarative (no code); code plug-ins need a trust/signing model first.
- External actions (WhatsApp own chat, cloud vision) are allowed only by name and need
  exact-content approval each time; never batched.
- Everyday browsers are never controlled; Navya reads the web with its own Chromium.
- Cloud vision is on in the user's `.env` (`NAVYA_CLOUD_SHARE_SCREENSHOTS=1`), with approval
  per screenshot and privacy zones applied.
- Microphone code is allowed only in `microphone.py` (bounded push-to-talk; enforced by tests).
