# Launch video: "Watch it work. Keep the receipt."

A 75–90 second video introducing Navya. The one idea to land: **an AI that uses your
computer for you, where you can see every move, and that proves what it did and what left
your PC.** Other agents look like a cursor flailing around. Navya looks deliberate: the screen
dims, a glowing ring lands on exactly what it's about to touch, and a caption says it out loud.

## The hook (first 5 seconds)
Black screen, one line of text: *"Would you let an AI use your computer?"*
Cut to the desktop: the screen dims, a blue ring snaps onto a button, the caption reads
**"Clicking “Save” in Notepad"**. Voice-over: *"What if you could watch every move?"*

## Shot list

| # | Time | What's on screen | Prompt / action | Voice-over (suggested) |
|---|------|------------------|-----------------|------------------------|
| 1 | 0:00–0:05 | Hook (above) | | "Would you let an AI use your computer? …What if you could watch every move?" |
| 2 | 0:05–0:15 | Navya window, typing the request | `What is 12 times 3? Use the calculator` | "This is Navya. You ask in plain words." |
| 3 | 0:15–0:25 | Calculator opens; the ring hops key to key; caption "Entering 12*3= in Calculator"; answer 36 | | "It dims everything else and rings exactly what it touches, before it touches it." |
| 4 | 0:25–0:35 | Approval card centre screen | `Read notes.md and save a summary in summary.md` → **Approve once** | "Anything that changes something waits for your OK." |
| 5 | 0:35–0:50 | WhatsApp: chat opens, the message box ringed in **amber**, caption "Sending “reaching at 7” to Mom on WhatsApp", approval card shows contact + exact text | `Text Mom on WhatsApp: reaching at 7` (use your own chat or a friend who agreed) | "Amber means it leaves your PC. You see who it's going to and the exact words, every single time." |
| 6 | 0:50–0:58 | Privacy X-Ray: green shields over a password manager / bank tab | Click **Privacy X-Ray** | "Your passwords and bank? Blacked out before Navya even reads the screen." |
| 7 | 0:58–1:08 | The **Task Receipt** pops up: steps ✓, "WHAT LEFT YOUR PC", "Audit log verified" | (appears after the task) | "And when it's done, you get a receipt. What it did, what you approved, and exactly what left your computer." |
| 8 | 1:08–1:15 | Teach by showing: the recording bar, then the saved skill replaying with Spotlight | **Teach by showing** | "Show it a task once, and it learns it." |
| 9 | 1:15–1:25 | Logo + tagline: **Navya — watch it work, keep the receipt.** Local-first. Open source. Windows. | | "Navya. Local-first, open source. Watch it work, and keep the receipt." |

Optional cutaways: reminders popping up ("Remind me at 5 to call the bank"), voice
("Speak replies" + microphone), the local model badge "on this PC".

## Settings for filming
Put these in `.env` before recording, then restart `navya ui`:

```
NAVYA_SPOTLIGHT=1          # on by default; also the "Spotlight" switch in the window
NAVYA_SPOTLIGHT_BEAT=1.2   # seconds the ring rests on a target (default 0.6); slower reads better on video
NAVYA_RECEIPTS=1           # pop up the Task Receipt after each task (default on)
NAVYA_TAKEOVER=0           # optional: so moving your own mouse while filming doesn't pause Navya
```

- Record the **whole display** (OBS "Display Capture", or Win+Alt+R for Xbox Game Bar). The
  Spotlight layers are ordinary topmost windows, so recorders see them; Navya's own screen
  reads hide them automatically.
- Use 1920×1080 at 100–125% scaling; dark theme apps look best with the dim layer.
- Turn on **Allow real actions** in the window (otherwise Navya previews without acting).
- The receipt images are saved in `data/receipts/` for the closing shot or a thumbnail.

## Prompts known to work
Each of these passes the evaluation suite with Nemotron (`navya eval --model nvidia`):
- `What is 12 times 3? Use the calculator`
- `Read notes.md and tell me who owns the slides`
- `Text Mom on WhatsApp: reaching at 7` (needs `NAVYA_WHATSAPP_MESSAGES=1`)
- `What did Mom ask me on WhatsApp?` (needs `NAVYA_WHATSAPP_READ=1`; shows the cloud-consent prompt)
- `Remind me in 2 minutes to stretch`
- `Type 'hello there' into the Writer window` (eval app; for the video use Notepad)

## Don'ts
- Don't show real contacts' chats or names you don't have permission to show. Use your own
  chat ("Message yourself"), or a friend who agreed, for the WhatsApp shot.
- Don't record your API keys: `.env` should never be on screen.
- Blur notifications, or turn on Do Not Disturb, before recording.

## Thumbnail / poster ideas
- A dimmed desktop with one glowing ring and the caption "Typing “3” into Hours".
- The Task Receipt card, with "NOTHING LEFT YOUR PC" in green.
