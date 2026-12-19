# Navya roadmap: matching and beating Skydive

Last updated 2026-12-19.

## 1. What Skydive (macOS) does

Skydive launched on 14 December 2026 as a mode of the ChatGPT desktop app for macOS (Pro and
Business Premium plans). From OpenAI's announcement and early reviews:

| Capability | Skydive |
|---|---|
| Control | Sees the screen and clicks, types and navigates **any app** (reviewers used Photoshop and calendars) |
| Perception | Streams **live video** of the desktop to the model instead of screenshots; OpenAI claims 10x to 26x faster than its earlier computer use |
| Interface | **Voice-first**, speak while it works, typed input also; understands "that" / "this" from what is on screen |
| Taking over | Moving the mouse takes control back; **Esc twice** stops; a Stop button |
| Feedback | A small bar at the top of the screen with brief activity updates |
| Safety | Pauses a few seconds before sending messages or deleting files; screen video and audio not saved |
| Limits | Mac only, paid plans only, cloud only, shared usage allowance; no "blackout zones" for sensitive windows; reviewers report wrong-app mistakes and having to stop it; cannot run while the Mac is locked |

## 2. Where Navya stands

| Area | Navya today | Gap to Skydive | Where Navya is already ahead |
|---|---|---|---|
| App control | Allowlisted apps (Notepad, Calculator, Paint) plus skills (Clock), WhatsApp (own chat, named contacts, chat reading; opt-in), web reading | Cannot operate arbitrary apps | Exact per-action approvals, skills that pin what each app may do |
| Perception | Accessibility trees, local OCR as Markdown, opt-in cloud vision | No continuous perception; no "this/that" grounding | Screen stays on the PC by default |
| Speed | One model turn per few steps, 3 to 15 s per turn | Much slower | Free local model and free NVIDIA tier |
| Voice | Push-to-talk, spoken replies, Ctrl+Alt+N summon | No continuous conversation, no barge-in | Offline speech |
| Taking over | Stop/Pause buttons, `navya stop`, Ctrl+C | No mouse or Esc takeover | |
| Feedback | Activity log in the main window | No on-screen overlay | |
| Safety and trust | Dry run, policy, approvals, hash-chained audit, eval suite | | **Privacy zones** are missing on both sides: an opportunity |
| Platform | Windows, now | | Skydive has no Windows version yet |

## 3. Phased plan

Each phase is built test-first, measured with `navya eval` where it touches the agent, and
checked on real apps before it is called done.

### Phase 1: You stay in charge (control and feel) — done 2026-12-17
1. **Take back control:** moving the mouse while Navya works pauses it; pressing **Esc twice**
   stops it. Navya's own clicks do not count. (Skydive parity.)
2. **Live overlay:** a small always-on-top bar at the top of the screen showing the current
   step, with Pause and Stop. (Skydive parity.)
3. **Privacy zones:** windows of password managers, banking sites, private browsing and any
   app you list are blacked out before any OCR, screenshot or cloud vision. (Beyond Skydive,
   which has no blackout zones.)

### Phase 2: Any app, safely — done 2026-12-17
1. **"This / that":** an observation of the control under the mouse pointer and the focused
   window, so "click that", "summarise this" work.
2. **Read any app:** accessibility snapshot of whichever window is in front, read-only.
3. **Control any app for one task:** a single approval grants control of one named app for one
   task (never shells or system tools), instead of needing a skill first.
4. **Vision fallback:** `desktop.click_text` handles visible text via local OCR; for icons
   without text, `desktop.find_icon` (opt-in `NAVYA_CLOUD_SHARE_SCREENSHOTS=1`, external
   approval, privacy-redacted window screenshot) locates and highlights the box before
   `desktop.click_icon` clicks after interactive approval.

### Phase 3: Speed — done 2026-12-17

Measured on the 38-task eval with NVIDIA's free tier (all 38/38): Ultra alone 569 s (slowest call 54.6 s); Lightning alone 1,110 s (it is slower per call); Ultra first with Lightning hedging calls over 12 s (the default) 527 s, slowest call 26.0 s.
1. **Two-speed brain:** a fast model (Nemotron Lightning) for routine steps, the large model for
   planning and recovery.
2. **Scoped plan approval:** approve "these steps in this app" once instead of each click, for
   interactive (not external or destructive) steps.
3. **Event-driven observation:** pre-observe obvious first targets (files, time, URLs, screen
   text, front/named windows), wait for UIA control changes after input steps before
   re-inspecting, skip duplicate inspections, and honour same-turn completion for terminal steps.

### Phase 4: Voice-first conversation — done 2026-12-17 (Whisper `base.en` kept: 1.8% vs 2.7% clean / 0.75 s vs 1.94 s clip for `small.en`, and 26.5% for Windows)
1. Conversation mode: listen, act, speak, listen again, with barge-in to interrupt.
2. Spoken approvals ("yes, send it") alongside the dialog, raced in the desktop window's
   Conversation mode (first answer wins, unclear = no).
3. Evaluate a stronger offline recogniser (for example Whisper-class models) against the
   Windows recogniser (`base.en` chosen over Windows and `small.en`).

### Phase 5: Breadth and reliability — done 2026-12-17 (To Do exposes no controls; Calendar not tried)
1. Skills for installed apps: Sticky Notes, Microsoft To Do, Media Player, Calendar, VLC.
2. **Learn an app:** generate a draft skill from an app's accessibility tree for the user to
   review and enable.
3. Real-app smoke tests alongside the simulated eval suite.

**Reliability pass, 2026-12-18:** dialogs that pop up after a click are reported and read
(by local OCR while a modal dialog blocks the app); typing is paced (Windows 11 Notepad
garbled the default pace) and read back; hidden controls are never clicked. Eval 38/38.

### Phase 6: Continuous perception (research) — first step done 2026-12-18
Apps that expose almost no accessibility controls are read by local screen text while a task
runs, and text that appeared since the previous look is marked new. Next: on-device vision.

Low-frame-rate local screen understanding and on-device vision models when hardware allows.

### Phase 7: Reminders and routines — done 2026-12-18
Reminders pop up and can be snoozed; routines run read-only on a schedule (full eval 50/50).

### Phase 8: Teach by showing — done 2026-12-18
`navya teach NAME` or the window's **Teach by showing** button records a task once and writes
a disabled draft skill; verified live on a throwaway app and replayed with new values.

Detailed plan: [PLAN-reminders-and-teaching.md](PLAN-reminders-and-teaching.md).


## 4. Round two: Skydive's help page, 19 Dec 2026

OpenAI's Skydive help page (learn.chatgpt.com) adds details the launch coverage did not have:

| Skydive | Navya today | Next |
|---|---|---|
| **Windows support** (Windows 10 2004+), rolling out by account | Windows-first | "Only on Windows" is no longer a lead; the leads are below |
| **Draws on the screen**: annotations and "where to click" help | Spotlight rings the control Navya itself acts on | **Show me how** (9.1) |
| **Text bar at the top edge** with a mic, opened by Ctrl+Shift+Space, taskbar icon | Full window, Ctrl+Alt+N summon, top overlay only while working | **Quick bar** (9.3), tray icon (9.6) |
| **Steer mid-task**: keep talking or type a follow-up while it works | Pause/Stop; a new message waits for the task to end | **Steer while working** (9.2) |
| Take over with the mouse, **resumes when you pause** | Takeover pauses; you press Resume | **Auto-resume** (9.4) |
| Settings: **custom instructions**, **mouse speed**, model speed, memory reset | Memory, three modes, no instructions or pointer speed | **Settings panel** (9.5) |
| Review before sending messages or deleting files | Exact-content approval on every external or destructive step | Ahead |
| Cloud only, paid plans ($100+/month), usage caps; video and audio stream to OpenAI | Local model or free tier; screen stays on the PC by default; privacy zones | Ahead |
| No receipts, no audit trail, no app permissions per task | Task receipts, hash-chained audit log, Privacy X-Ray, per-task app grants | Ahead |
| | WhatsApp skills, Ask Claude, reminders and routines, teach by showing | Ahead |

### Phase 9: Skydive's new tricks, Navya's way

1. **Show me how** (on-screen guide) — done 2026-12-19, checked live on Calculator: "Show me where Save is in Notepad" puts a glowing pointer
   and a caption on that control without clicking it. "Walk me through ..." points at one step,
   waits until *you* click it, then points at the next, so you learn the app instead of Navya
   doing it. Read-only: works in any non-private window, needs no approval.
2. **Steer while working** — done 2026-12-19: type (or say) a follow-up while a task runs; it reaches the agent
   at its next turn as a note from you ("use the other file", "stop after this one").
3. **Quick bar** — done 2026-12-19 (Ctrl+Alt+B): a slim bar at the top edge of the screen (a hotkey or the tray) to type or
   speak a request without opening the full window; replies appear as a bubble under it.
4. **Auto-resume after takeover (opt-in)** — done 2026-12-19: when you stop moving the mouse, a 3-second
   countdown, then Navya carries on; any movement restarts it.
5. **Settings panel** — done 2026-12-19 (model choice stays in the window's mode buttons): custom instructions (rules every plan follows), pointer speed (Navya's
   pointer glides visibly to each target so you can follow and steer), the model choice, and
   "forget everything".
6. **Tray icon** — done 2026-12-19 (pywin32, no new dependency): open, quick bar, stop, settings, quit.

Order: 9.1 first (it reuses Spotlight and the any-app readers, and is the most visible
demo), then 9.2 and 9.3 together (they share the follow-up path), then 9.4 to 9.6.


## 5. Phase 10: Trust you can feel, and a friendlier first hour

Phase 9 closed the gap with Skydive's features. Phase 10 leans into what a cloud agent cannot
easily offer, and into making the first hour with Navya easy.

1. ✅ **Undo the last task:** every file Navya creates, copies, moves or makes a folder for is
   journalled. One **Undo** button on the reply (or `navya undo`) puts things back: created
   files go to Navya's undo folder rather than being deleted, moves are reversed, empty folders
   removed, and anything you edited since is left alone and named. (Skydive has no undo.)
2. ✅ **Explain this screen:** "What do these buttons do?" puts numbered callouts on several
   controls at once, with a short legend, building on Show me how's pointer. Read-only.
3. ✅ **Mic in the quick bar:** a 🎤 button in the bar to speak a request or a steering note,
   like Skydive's bar.
4. ✅ **First-run welcome:** three short steps the first time Navya opens: pick a brain (Simple,
   Local AI with a live Ollama check, or Cloud AI), a 20-second safety tour (dry run,
   approvals, Esc twice, privacy zones), and a theme.
5. ✅ **Do it again, or make it a routine:** right-click a past task in Recent tasks to run it
   again or turn it into a daily routine.

Phase 10 done 2026-12-19: Undo and Explain this screen checked live, the welcome checked on screen in both themes, the mic and right-click menu covered by tests.


## 6. Phase 11: Navya keeps an eye out for you

Phases 9 and 10 made Navya good at doing things while you watch. Phase 11 is about the times
you look away: it watches for you, tells you when something happens, and gives you more say over
what it may never look at.

1. ✅ **Tell me when…:** "Tell me when Calculator shows 42", "Let me know when Notepad closes",
   "Tell me when report.txt appears in my workspace". Navya checks quietly every few seconds
   (read-only, at most 5 watches, each gives up after 30 minutes unless you say "for 2 hours")
   and tells you when it happens. "Stop watching" cancels them. Private windows can't be watched.
2. ✅ **Desktop notifications:** when a task, watch or routine finishes while Navya's window is in
   the background, a Windows notification comes from the tray icon; clicking it opens Navya.
   It can be turned off in Settings. (Reminders and routines keep their own pop-up.)
3. ✅ **Your private apps:** a list in Settings of extra apps (`app.exe`) or window-title words
   that Navya must never read, capture or control, on top of the built-in password managers and
   banking pages. It replaces editing `NAVYA_PRIVATE_APPS` by hand (which still works).
4. ✅ **Clipboard helper:** "Summarise what I copied", "Fix the grammar in my clipboard". The
   clipboard is read only when you ask, and sharing it with a cloud model needs your OK.
5. ✅ **Your week with Navya:** "What did you do for me this week?" sums up tasks, files changed,
   messages sent and more, from the history kept on this PC (real steps only, no estimates).

Phase 11 done 2026-12-19: a watch on Calculator, a tray notification, a clipboard round trip and a recap of real history checked live.


## 7. Phase 12: Navya fits the way you work

Navya now does a lot; Phase 12 makes it quicker to reach and more comfortable to use every day,
learning from your own history on this PC (never a model, never the cloud).

1. ✅ **Smart suggestions:** the new-chat screen shows a "For you" row built from what you
   actually ask, favouring what you usually ask around this time of day. Requests that only
   send messages are never suggested. When you've asked the same thing on three different
   days, the reply offers **Make it a routine**.
2. ✅ **Slash commands:** type `/` in the message box for a short menu: `/undo`, `/recap`,
   `/clipboard`, `/stop-watching`, `/new`, `/theme`, `/settings`, `/welcome`, `/quickbar`.
   Arrow keys pick, Enter runs, Esc closes.
3. ✅ **Text size:** Small, Normal, Large or Extra large in Settings, applied to the chat at
   once, for comfort and accessibility.
4. **Save my week as a report:** "Save my week as a report" writes the recap and the list of
   tasks to a Markdown file in your workspace (undoable like every file change).
5. **What did I approve?:** a list of your approvals and denials from the audit log, with
   what each one was for, in the Privacy X-Ray window.

12.1 to 12.3 done 2026-12-19 (checked on screen with sample history). Next: 12.4 and 12.5.
