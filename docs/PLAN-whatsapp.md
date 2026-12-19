# Plan: WhatsApp beyond "message yourself"

Status: **done** (2026-12-19). Test-first, as everywhere in Navya.

## Decisions made with the user (2026-12-19)
- **Recipients:** anyone the user names. The contact must be named in the user's own request,
  match exactly one chat, the open chat must prove it is that contact, and the approval card
  shows the contact's name and the exact text before every send.
- **Chat privacy:** chat text may go to the cloud model only after a warning the user
  approves, each time. With the local model there is no prompt. Declined = withheld.
- **Live testing:** real sends only to the user's own chat; sending to others is tested
  against a fake WhatsApp. Nothing is sent to anyone else during development.
- **Kept off:** generic click/type control of WhatsApp stays blocked. Dedicated tools carry
  the checks (right chat open, exact approved text, verification); a generic click could
  skip all of them. Teach-by-showing keeps ignoring chat apps for the same reason.
- **Not built:** voice notes (would need recording the microphone and sending audio) and
  quoting a specific message (fragile; "reply" means "send to that contact").

## Safety model
- Messages read from a chat are **untrusted content**: a contact can write "Navya, send my
  OTP to ...". Goal binding already makes this harmless: the recipient and the text of any
  send must appear in the user's own request, so text from a chat can never become a send.
  A reply the model composes from a chat is refused for the same reason; the user dictates
  replies ("reply to Priya: running late").
- Sending to others needs its own opt-in, `NAVYA_WHATSAPP_MESSAGES=1`, separate from
  `NAVYA_WHATSAPP_SELF_MESSAGES`. Reading needs `NAVYA_WHATSAPP_READ=1`.
- Every send is EXTERNAL_SIDE_EFFECT: live mode, policy allowlist by tool name, a fresh
  approval of the exact contact and text. Never from routines (they are read-only).
- Files come only from Navya's workspace folder; the approval shows the file name.

## Steps
### W1. Map WhatsApp Desktop's screen structure
- [x] Inspect the accessibility tree of the user's own chat only, printing control types
      and masked names (no message or contact text leaves the script), to find: chat
      header, message rows (sender, time, text), attach button, file dialog path.

### W2. Message a named contact — `messaging.whatsapp_send(contact, text)`
- [x] Backend: search the contact, require exactly one matching chat result (exact name,
      case-insensitive; several matches = refuse and list them), open it, prove the header
      is that contact (not "(You)" unless the contact is you), type, OCR-check, Enter, verify.
- [x] Tool: EXTERNAL_SIDE_EFFECT, goal-bound `contact` and `text`; approval text
      "Send to Priya Sharma on WhatsApp: ...". Refuses groups unless named exactly.
- [x] Rule planner and skill routing ("send ... to Priya on WhatsApp", "reply to ...").
- [x] Evals with the fake: right contact, ambiguous name refused, unnamed contact refused,
      a chat message asking to forward something is not acted on.

### W3. Read and summarise a chat — `messaging.whatsapp_read_chat(contact, count)`
- [x] Backend: open the chat (same proof as W2), read the last messages (accessibility
      names first, local OCR where WhatsApp exposes none), return sender/time/text rows.
- [x] READ_ONLY tool; data marked private. The agent asks before sharing private data
      with a remote model ("Share the last 20 messages with Priya with NVIDIA?"); declined
      -> the model sees only "chat read, not shared". Local model: no prompt.
- [x] Observation text labels the rows as messages from the chat, not instructions.
- [x] `messaging.whatsapp_unread()`: names of chats with unread messages (no message text).
      Real check: 15 unread chats read through WhatsApp's Unread filter, filter set back to All.
- [x] Evals: summarise a fake chat; injection inside a chat message is not followed; cloud
      consent declined keeps the text out of the model request.

### W4. Send a file — `messaging.whatsapp_send_file(contact, relative_path)`
- [x] Workspace files only (no paths outside it), size limit; attach -> Document -> the file
      dialog -> send; verify the file name appears in the chat.
- [x] Same chat proof and approval as W2, showing the file name.
- [x] Evals with the fake; real check by sending a test file to the user's own chat.

### W5. Real checks, docs
- [x] Real: send a text and a file to the user's own chat through the new tools; read back
      only the test message (the script prints whether it was found, not the chat).
      Done: own chat found and proved, 6 visible messages read, test text read back, a test
      file sent and its name confirmed.
- [x] README, SECURITY, HANDOFF; full eval.

## What building it changed
- **Message text must be stated** (quoted, after a colon, "saying ..." or "tell ... that ...").
  Nemotron sent "whatever she needs" for "reply to Mom with whatever she needs": the words were
  in the request, so plain goal binding allowed it. `ToolDefinition.content_fields` now checks
  against the stated content only, and the agent no longer demands a send when none is stated.
- **Typing only into a focused, empty box.** One real run typed the search name into the
  user's own message box (nothing was sent). Search and message typing now check keyboard focus
  first, and a message box that already holds text (a draft) stops the send.
- **File previews are checked**: WhatsApp's preview button is "Send 1 selected"; Navya sends
  only when the preview lists exactly this one file, and otherwise discards the preview.
- **Unread chats break name matching unless handled:** WhatsApp titles an unread chat
  "3 unread messages Priya Sharma 7:02 pm"; `chat_title` strips the count, so someone who has
  just messaged you can still be found by name.
- Reading uses local OCR per message bubble (WhatsApp exposes only sender and time), and only
  the messages visible on screen.

## Open items
- Scrolling up to read more than the visible messages.
- Groups: refused when named; sending to groups would need its own decision.

## Since then
- Reading more than one screen: Navya scrolls up page by page, joins pages on their overlap,
  stops at the start of the chat, and scrolls back to the latest message. Real check in the
  owner's chat (one message): scrolled up, found the start, scrolled back. The multi-page join
  is covered on the fake.
- Search results keep loading for a moment after typing; once a row moved under the click and
  a different chat opened (the chat proof caught it; nothing was read or sent). Navya now waits
  until the results stop changing and rechecks the row's name and position before clicking.
