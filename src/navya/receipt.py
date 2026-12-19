"""Task Receipt: what Navya did, what you approved, and exactly what left your PC.

Built after every task from the plan, the results and the task's own lines in the
hash-chained audit log, then drawn as a shareable 1080px card. Secret-looking text is
scrubbed; nothing is read from the screen.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from navya.audit import scrub, verify_chain
from navya.schemas import TaskPlan, TaskResult
from navya.spotlight import caption_for

BG, SURFACE, CARD, TEXT, MUTED = "#111318", "#191c23", "#232733", "#f3f4f6", "#9aa3b2"
ACCENT, OK, WARN, BAD, VIOLET = "#57c8ff", "#6ccb5f", "#ffb347", "#ff8a95", "#c9a2ff"
_STATUS_COLOR = {"done": OK, "previewed": MUTED, "failed": BAD, "not run": MUTED, "refused": BAD}
_STATUS_MARK = {"done": "✓", "previewed": "◌", "failed": "✕", "not run": "–", "refused": "✕"}


@dataclass(frozen=True, slots=True)
class ReceiptStep:
    text: str
    status: str  # done, previewed (dry run), failed, refused, not run


@dataclass
class Receipt:
    goal: str
    state: str
    steps: list[ReceiptStep]
    approvals: int
    left_pc: list[str]
    kept: list[str]
    model: str
    remote: bool
    seconds: float
    audit_ok: bool | None  # None: no audit log
    fingerprint: str
    answer: str = ""
    when: datetime = field(default_factory=datetime.now)

    @property
    def stayed_local(self) -> bool:
        return not self.remote and not any("went to" in line for line in self.left_pc)


def _events(audit: Path, task_id: str) -> list[dict[str, Any]]:
    if not audit.exists():
        return []
    found = []
    for line in audit.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if str(event.get("task_id")) == task_id:
            found.append(event)
    return found


def _sent(event: dict[str, Any], a: dict[str, Any]) -> str:
    """The audit log keeps only lengths of message text; ``a`` are the step's own arguments."""

    contact = scrub(str(a.get("contact", "")))
    if event["tool_name"] == "messaging.whatsapp_send":
        return f"WhatsApp message to {contact}: “{scrub(str(a.get('text', '')))[:60]}” (you approved it)"
    if event["tool_name"] == "messaging.whatsapp_send_file":
        return f"File {scrub(str(a.get('relative_path', '')))} to {contact} on WhatsApp (you approved it)"
    if event["tool_name"] == "messaging.whatsapp_to_self":
        return f"WhatsApp note to yourself: “{scrub(str(a.get('text', '')))[:60]}” (you approved it)"
    if event["tool_name"] in {"screen.describe", "desktop.find_icon"}:
        return "One privacy-redacted screenshot to the cloud vision model (you approved it)"
    return f"{event['tool_name']} (you approved it)"


def build_receipt(
    plan: TaskPlan,
    result: TaskResult,
    audit: Path,
    model: str,
    remote: bool,
    seconds: float,
    answer: str = "",
) -> Receipt:
    steps = []
    for index, call in enumerate(plan.steps):
        if index >= len(result.results):
            status = "not run"
        else:
            item = result.results[index]
            status = ("previewed" if item.skipped else "done" if item.success
                      else "refused" if "must appear" in item.message or "blocked" in item.message.lower()
                      else "failed")
        steps.append(ReceiptStep(scrub(caption_for(call.name, call.arguments)), status))

    events = _events(audit, str(plan.task_id))
    approvals = sum(1 for e in events if e.get("decision") == "approved"
                    and e.get("tool_name") != "cloud.share_private")
    left, kept = [], []
    planned: dict[str, list[dict[str, Any]]] = {}
    for call in plan.steps:
        planned.setdefault(call.name, []).append(dict(call.arguments))
    cloud_name = f"{model} (cloud)"
    if remote:
        left.append(f"Your request and Navya's notes went to {cloud_name}")
    for event in events:
        if event.get("tool_name") == "cloud.share_private":
            a = event.get("arguments") or {}
            chat, count = scrub(str(a.get("chat", ""))), a.get("messages", 0)
            if event.get("outcome") == "shared":
                left.append(f"{count} messages from your chat with {chat} went to {model} "
                            "(you allowed it)")
            else:
                kept.append(f"Your chat with {chat} stayed on this PC (you declined)")
        elif event.get("risk") == "external_side_effect" and event.get("outcome") in {
                "completed", "unverified"}:
            queue = planned.get(str(event.get("tool_name")), [])
            left.append(_sent(event, queue.pop(0) if queue else {}))
    kept.append("Screen reading, files and everything else stayed on this PC")
    verdict = verify_chain(audit) is None if audit.exists() else None
    fingerprint = (events[-1].get("hash", "") if events else "")[:12] or "-" * 12
    return Receipt(
        goal=scrub(plan.goal)[:300], state=result.state.value, steps=steps, approvals=approvals,
        left_pc=left, kept=kept, model=model, remote=remote, seconds=seconds,
        audit_ok=verdict, fingerprint=fingerprint, answer=scrub(answer)[:240],
    )


def _font(size: int, bold: bool = False) -> Any:
    names = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")
    for name in (*names, "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _symbol_font(size: int) -> Any:
    for name in ("seguisym.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int, lines: int = 3) -> list[str]:
    words, out, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
        else:
            if line:
                out.append(line)
            line = word
        if len(out) == lines:
            break
    if line and len(out) < lines:
        out.append(line)
    if len(out) == lines and " ".join(out) != " ".join(words):
        out[-1] = out[-1].rstrip(".,;") + "…"
    return out or [""]


def render_receipt(receipt: Receipt) -> Image.Image:
    """A 1080px wide dark card, sized to its content."""

    width, pad = 1080, 56
    inner = width - 2 * pad
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title, big, body, small = _font(22, True), _font(40, True), _font(25), _font(20)
    mark = _symbol_font(24)
    goal_lines = _wrap(probe, f"“{receipt.goal}”", big, inner, 3)
    steps = receipt.steps[:12]
    left = receipt.left_pc or []
    height = (pad + 40 + 30 + len(goal_lines) * 52 + 36 + 34 + 30 + len(steps) * 44
              + (30 if len(receipt.steps) > 12 else 0) + 48 + 44 + max(1, len(left)) * 40
              + len(receipt.kept) * 36 + 40 + 56 + pad - 8)
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((16, 16, width - 16, height - 16), radius=28, fill=SURFACE, outline=CARD,
                           width=2)
    y = pad
    draw.ellipse((pad, y + 6, pad + 16, y + 22), fill=ACCENT)
    draw.text((pad + 28, y), "NAVYA  ·  TASK RECEIPT", font=title, fill=TEXT)
    state = {"completed": ("COMPLETED", OK), "failed": ("STOPPED", BAD),
             "cancelled": ("CANCELLED", WARN)}.get(receipt.state, (receipt.state.upper(), MUTED))
    pill_w = int(draw.textlength(state[0], font=small)) + 36
    draw.rounded_rectangle((width - pad - pill_w, y - 2, width - pad, y + 32), radius=17,
                           outline=state[1], width=2)
    draw.text((width - pad - pill_w // 2, y + 15), state[0], font=small, fill=state[1], anchor="mm")
    y += 40
    meta = (f"{receipt.when:%d %b %Y, %H:%M}   ·   {receipt.seconds:.0f} s   ·   "
            f"{receipt.model}{' (cloud)' if receipt.remote else ' (on this PC)'}")
    draw.text((pad, y), meta, font=small, fill=MUTED)
    y += 30
    for line in goal_lines:
        draw.text((pad, y), line, font=big, fill=TEXT)
        y += 52
    y += 36

    draw.text((pad, y), f"WHAT NAVYA DID  ·  {len(receipt.steps)} STEPS  ·  "
              f"{receipt.approvals} APPROVED BY YOU", font=small, fill=ACCENT)
    y += 34 + 30 - 24
    for number, step in enumerate(steps, start=1):
        color = _STATUS_COLOR.get(step.status, MUTED)
        draw.ellipse((pad, y, pad + 30, y + 30), outline=color, width=2)
        draw.text((pad + 15, y + 15), _STATUS_MARK.get(step.status, "•"), font=mark, fill=color,
                  anchor="mm")
        text = _wrap(draw, step.text, body, inner - 220, 1)[0]
        draw.text((pad + 46, y + 15), text, font=body, fill=TEXT, anchor="lm")
        draw.text((width - pad, y + 15), step.status, font=small, fill=color, anchor="rm")
        y += 44
    if len(receipt.steps) > 12:
        draw.text((pad + 46, y), f"+ {len(receipt.steps) - 12} more", font=small, fill=MUTED)
        y += 30
    y += 24
    draw.line((pad, y, width - pad, y), fill=CARD, width=2)
    y += 24

    if left:
        draw.text((pad, y), "WHAT LEFT YOUR PC", font=small, fill=WARN)
        y += 44
        for line in left:
            draw.text((pad, y), "↗", font=mark, fill=WARN)
            draw.text((pad + 36, y), _wrap(draw, line, body, inner - 40, 1)[0], font=body, fill=TEXT)
            y += 40
    else:
        draw.text((pad, y), "NOTHING LEFT YOUR PC", font=small, fill=OK)
        y += 44
        draw.text((pad, y), "Everything ran on this computer.", font=body, fill=TEXT)
        y += 40
    for line in receipt.kept:
        draw.text((pad, y), "🛡" if "declined" in line else "•", font=mark,
                  fill=VIOLET if "declined" in line else OK)
        draw.text((pad + 36, y), _wrap(draw, line, small, inner - 40, 1)[0], font=small, fill=MUTED)
        y += 36
    y += 40

    seal = {True: ("Audit log verified", OK), False: ("Audit log changed since!", BAD),
            None: ("No audit log", MUTED)}[receipt.audit_ok]
    draw.rounded_rectangle((pad, y, width - pad, y + 56), radius=16, fill=CARD)
    draw.text((pad + 22, y + 28), "✔" if receipt.audit_ok else "!", font=mark, fill=seal[1],
              anchor="lm")
    draw.text((pad + 54, y + 28), f"{seal[0]}  ·  #{receipt.fingerprint}", font=small,
              fill=seal[1], anchor="lm")
    draw.text((width - pad - 22, y + 28), "Checked · approved · logged", font=small, fill=MUTED,
              anchor="rm")
    return image


def save_receipt(image: Image.Image, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"receipt-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
    image.save(path, format="PNG")
    return path


def receipt_for_task(plan: TaskPlan, result: TaskResult, data_dir: Path, model: str, remote: bool,
                     seconds: float, answer: str = "") -> tuple[Receipt, Path]:
    """Build, draw and save the receipt for one task; returns it and the PNG path."""

    data = build_receipt(plan, result, data_dir / "audit.jsonl", model=model, remote=remote,
                         seconds=seconds, answer=answer)
    return data, save_receipt(render_receipt(data), data_dir / "receipts")


def model_label(model: Any) -> str:
    """'Nemotron', 'qwen2.5:3b'... for the receipt."""

    inner = getattr(model, "strong", model)
    name = str(getattr(inner, "model", "") or type(inner).__name__)
    return "Nemotron" if "nemotron" in name.lower() else name.split("/")[-1][:30]
