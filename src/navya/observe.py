"""Turn tool results into short text for people and models."""

from __future__ import annotations

from typing import Any

from navya.schemas import ToolResult

_LIMIT = 1_500


def describe_data(data: dict[str, Any]) -> str:
    """The useful part of a tool's data as one short piece of text."""

    if "files" in data:
        return "files: " + (", ".join(data["files"]) or "no files yet")
    if "controls" in data:
        names = [str(c["name"]) for c in data["controls"]]
        shown = [n for n in names if n.lower().startswith("display")]
        rest = [n for n in names if n not in shown]
        return "; ".join([*shown, "controls: " + ", ".join(rest[:80])])
    if "title" in data and "headings" in data:
        headings = "; ".join(str(h) for h in data["headings"][:15])
        text = str(data.get("visible_text", ""))[:800]
        return f"title: {data['title']}\nheadings: {headings}\ntext: {text}"
    for key in ("content", "text", "utc", "title", "path", "clicked", "typed_into"):
        if key in data:
            return f"{key}: {str(data[key])[:_LIMIT]}"
    if data.get("note"):
        return f"{data['note']}; window: {data.get('window_title', '')}"
    if "launched" in data:
        title = data.get("window_title")
        return f"launched {data['launched']}" + (f"; window: {title}" if title else "; no window seen yet")
    return "done"


def describe(result: ToolResult) -> str:
    """One line a person can read in the activity log."""

    if result.skipped:
        return f"{result.tool_name}: not done (dry run)"
    if not result.success:
        return f"{result.tool_name}: {result.message}"
    return f"{result.tool_name}: {describe_data(result.data)}"
