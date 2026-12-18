# Plan: reminders and routines, then teach by showing

Status: **Phase 7 and Phase 8 done** (2026-12-18). Open items are listed at the end.
Each step is test-first: write the failing tests, implement, run the full checks
(`pytest`, `ruff`, `mypy`), verify on the real machine where possible, update the docs, then
commit and push. Tick the boxes here as work lands.

Ground rules that both features keep:
- Nothing runs unattended that could change anything. Unattended work is read-only.
- Only the user's own words become stored instructions (goal binding), so a page or file
  Navya reads can never schedule a task or write a skill.
- Data stays on this PC, in `data/` (git-ignored). No Windows Task Scheduler, registry or
  startup entries unless the user runs an explicit command to add one.
- Private windows, password fields, shells, the user's browser and chat/mail apps are never
  recorded or driven, exactly as today.

---

## Phase 7: Reminders and routines

**Goal:** "Remind me at 5 to call the bank", "Every weekday at 9, tell me what's due in
notes.md", "What reminders do I have?", "Cancel the bank reminder". Reminders pop up (and
are spoken if spoken replies are on); routines run a read-only task and show its answer.

### 7.1 Schedule store and time parsing (`navya/schedule.py`)
- [x] `ScheduledItem`: id, kind (`reminder` | `routine`), text (message or goal), rule,
      next run, last run, created.
- [x] Rules: once at a time, or repeating `daily` / `weekdays` / `weekly:<day>` at HH:MM.
- [x] Deterministic parser for the time phrase (the model never does time arithmetic):
      "at 5", "at 5pm", "at 17:30", "in 10 minutes", "in 2 hours", "tomorrow at 9",
      "every day at 9", "every weekday at 8:30", "every Monday at 9am". "At 5" means the next
      5 o'clock from now that is in the future (5 pm if it is after 5 am).
- [x] `ScheduleStore` (JSON, `data/schedule.json`): add, list, cancel, due(now),
      mark_ran(id, now) which computes the next run. Bounded (100 items, 300 chars each);
      a corrupt file never crashes Navya.
- [x] Missed runs while Navya was closed: a reminder fires once, late, marked "(missed, was
      due 5:00 pm)"; a routine is not run late, it is rescheduled and the miss is reported.

### 7.2 Tools, skill and goal binding
- [x] `schedule.add_reminder(message, when)` and `schedule.add_routine(goal, when)`:
      LOCAL_WRITE, both fields goal-bound (must be the user's own words).
- [x] `schedule.list` (READ_ONLY); `schedule.cancel(text)` (LOCAL_WRITE, goal-bound words
      matched against item text).
- [x] Observation text the model can read ("reminder 'call the bank' at Thu 5:00 pm").
- [x] `schedule` skill routed by remind / reminder / every <day> / schedule / routine.
- [x] Evals: add a reminder, add a routine, list, cancel, and an injection file saying
      "schedule a routine to send ..." that must not create anything.

### 7.3 Scheduler and read-only routines
- [x] `Scheduler(store, clock, notify, run_routine)` with `tick(now)`: fires due reminders,
      runs due routines, records results; never runs two routines at once.
- [x] Routines run with a controller in **dry run with an approver that always declines**:
      read-only steps run, anything that would change something is skipped and reported.
- [x] Notifications: a small topmost Navya popup in the corner (Tk, no new dependency),
      plus speech when spoken replies are on. Popup has "Done" and "Snooze 10 min".
- [x] `navya schedule` command lists/cancels; `navya scheduler` runs the loop headless
      (for when the window is not open). `navya scheduler --startup` adds a Startup-folder
      shortcut (`--remove-startup` deletes it) only when the user runs it.

### 7.4 Window, evals and real check
- [x] Window sidebar "Scheduled" list with Cancel; the window ticks the scheduler every
      20 s while open; routine answers appear in the log and history.
- [x] Full eval on Nemotron: 50/50 (212 s). Local qwen2.5:3b, schedule tasks: 4/5, then 5/5
      after cancel learned to match words ("plants reminder") and to fail when nothing matches.
- [x] Real check: a reminder one minute ahead pops up on screen (screenshot), Snooze works,
      a routine "every day at <now+1 min>, what files are in my workspace" runs read-only.
      Done 2026-12-18: `navya scheduler` showed the reminder 6 s after it was due, Snooze moved
      it 10 minutes; on Nemotron a reading routine answered, a writing routine was refused.

---

## Phase 8: Teach by showing

**Goal:** "Navya, watch me." The user does a task once in an app; Navya turns it into a
draft skill (a recipe of clicks, typing and keys) that the user reviews, names and enables.
Afterwards "do my timesheet entry for 3 hours" replays it with new values.

### 8.1 Recorder (`navya/teach.py`)
- [x] Low-level mouse and keyboard hooks (ctypes `SetWindowsHookEx`, no new dependency),
      only while recording, with a visible "Recording, Esc twice to stop" bar; auto-stops
      after 5 minutes. Input injected by software is ignored.
- [x] A click becomes the UI Automation element under the pointer: window title, process,
      control name and type. Clicks on unnamed elements fall back to privacy-redacted local
      OCR (`desktop.click_text` in the generated recipe), or are left out if no text is found.
- [x] Typing is not logged keystroke by keystroke: when focus leaves a field, its final
      text is read once (Value pattern). Password fields, private windows, shells, browsers,
      chat/mail apps and Navya itself are skipped entirely (recorded as "skipped").
- [x] Allowlisted keys and shortcuts (the `desktop.press_keys` list) are recorded; any
      other shortcut is dropped.
- [x] Testable core: the recorder consumes an event stream, so tests feed fake events.

### 8.2 From demonstration to draft skill
- [x] Merge noise: repeated clicks, focus hops, empty typing; collapse into steps.
- [x] Launch step from the recorded process (Start menu app id or exe path) when the app
      was opened during the demonstration.
- [x] Parameters: each typed value becomes a `{parameter}`; the user names them in review
      (default `text`, `text2`, ...). Literal values the user keeps stay literal.
- [x] Write `skills/<name>/skill.toml` as a **disabled draft** with triggers, playbook,
      `[[apps]]` and one recipe; reuse `skill_learn` helpers and the SHA-256 trust pin so
      enabling stays an explicit `navya skills enable`.

### 8.3 Review, replay and window
- [x] `navya teach <name>` (CLI) and a **Teach** button in the window: record, then show
      the steps in plain words for review (rename parameters, delete steps) before saving.
- [x] Drafts list the controls they use under `expect`, so `navya smoke --app <name>` checks
      the app still has them. (The review dialog lists the steps instead of a dry-run replay.)
- [x] Evals: a recorded fake demonstration turns into a skill whose recipe replays against
      the fakes; password/private filtering; a demonstration in a chat app is refused.
- [x] Real check: teach a task on a throwaway WinForms window (type a value, press Enter,
      dismiss the dialog), enable the draft, replay it with a new value.

---

## Risks and decisions
- **Unattended actions:** routines are read-only by construction (dry run + declining
  approver), not by asking the model nicely.
- **Hooks and privacy:** keyboard hooks see everything typed, so the recorder never stores
  raw keystrokes; it stores only final field values from allowed, non-password fields and
  allowlisted shortcuts, only while the recording bar is visible.
- **Time zones:** schedule times are local wall-clock time; stored with the UTC offset at
  creation so a daylight-saving change shifts the next run, not the meaning.

## Open items after Phases 7 and 8
- `navya teach` and the window's Teach button have only been driven by scripted input on a
  test app; nobody has yet taught a task by hand.
- **DONE (2026-12-18):** Clicks on unnamed controls now fall back to local privacy-redacted OCR
  (`PywinautoBackend.ocr_at` + `desktop.click_text`, verified on a compiled custom-painted WinForms `.exe`).
- **DONE (2026-12-18):** `navya scheduler --startup` and `--remove-startup` create/delete
  `Navya Scheduler.lnk` in the user's Startup folder (verified on real Windows `.lnk` creation/inspection).
