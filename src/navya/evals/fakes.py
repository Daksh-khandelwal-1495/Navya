"""Simulated desktop, web pages and screen used by the eval suite."""

from __future__ import annotations

from contextlib import AbstractContextManager
from pathlib import Path
from types import TracebackType
from typing import Any

from navya.tools.desktop import DesktopAccessError, WindowInfo

_DIGITS = {
    "Zero": "0", "One": "1", "Two": "2", "Three": "3", "Four": "4",
    "Five": "5", "Six": "6", "Seven": "7", "Eight": "8", "Nine": "9",
}
_OPERATORS = {"Plus": "+", "Minus": "-", "Multiply by": "*", "Divide by": "/"}
_CALC = 200


def _apply(left: float, op: str, right: float) -> float:
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    return left / right if right else float("nan")


def _show(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:g}"


class FakeCalculator:
    """A desktop backend whose only app is a Windows-like Calculator."""

    def __init__(self) -> None:
        self.shell = WindowInfo(100, "Windows PowerShell", "powershell.exe")
        self._windows = [self.shell]
        self.front: WindowInfo | None = self.shell
        self.clicks: list[str] = []
        self._reset()

    def _reset(self) -> None:
        self.display = "0"
        self._total: float | None = None
        self._op: str | None = None
        self._fresh = True

    # DesktopBackend -----------------------------------------------------
    def launch(self, executable: str) -> None:
        if executable == "calc.exe" and all(w.handle != _CALC for w in self._windows):
            self._windows.append(WindowInfo(_CALC, "Calculator", "CalculatorApp.exe"))
        self.front = next((w for w in self._windows if w.handle == _CALC), self.front)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def foreground(self) -> WindowInfo | None:
        return self.front

    def focus(self, handle: int) -> None:
        self.front = next((w for w in self._windows if w.handle == handle), self.front)

    def list_controls(self, handle: int) -> list[dict[str, str]]:
        if handle != _CALC:
            return []
        buttons = [*_DIGITS, *_OPERATORS, "Equals", "Clear"]
        return [{"name": f"Display is {self.display}", "control_type": "Text"}] + [
            {"name": name, "control_type": "Button"} for name in buttons
        ]

    def click(self, handle: int, control_name: str) -> None:
        if handle != _CALC or control_name not in [*_DIGITS, *_OPERATORS, "Equals", "Clear"]:
            raise DesktopAccessError(f"No control named {control_name!r} in that window.")
        self.clicks.append(control_name)
        if control_name in _DIGITS:
            digit = _DIGITS[control_name]
            self.display = digit if self._fresh or self.display == "0" else self.display + digit
            self._fresh = False
        elif control_name in _OPERATORS:
            if self._op and self._total is not None and not self._fresh:
                self._total = _apply(self._total, self._op, float(self.display))
                self.display = _show(self._total)
            else:
                self._total = float(self.display)
            self._op, self._fresh = _OPERATORS[control_name], True
        elif control_name == "Equals" and self._op and self._total is not None:
            self.display = _show(_apply(self._total, self._op, float(self.display)))
            self._total, self._op, self._fresh = None, None, True
        elif control_name == "Clear":
            self._reset()

    def type_text(self, handle: int, control_name: str, text: str) -> None:
        raise DesktopAccessError("This control does not accept typed text.")


class _Locator:
    def __init__(self, text: str = "", texts: list[str] | None = None) -> None:
        self._text, self._texts = text, texts or []

    def inner_text(self) -> str:
        return self._text

    def all_inner_texts(self) -> list[str]:
        return self._texts


class _Page:
    def __init__(self, pages: dict[str, tuple[str, list[str], str]]) -> None:
        self.pages, self.url = pages, ""

    def goto(self, url: str, wait_until: str) -> None:
        if url not in self.pages:
            raise RuntimeError(f"404 Not Found: {url}")
        self.url = url

    def title(self) -> str:
        return self.pages[self.url][0]

    def locator(self, selector: str) -> _Locator:
        _title, headings, body = self.pages[self.url]
        return _Locator(text=body) if selector == "body" else _Locator(texts=headings)


class _Context:
    def __init__(self, pages: dict[str, tuple[str, list[str], str]]) -> None:
        self._pages = pages

    def new_page(self) -> _Page:
        return _Page(self._pages)

    def close(self) -> None:
        return None


class FakeWeb(AbstractContextManager["FakeWeb"]):
    """Stands in for Playwright: serves a fixed set of pages."""

    def __init__(self, pages: dict[str, tuple[str, list[str], str]]) -> None:
        self.chromium = self
        self._pages = pages

    def launch_persistent_context(self, **_kwargs: Any) -> _Context:
        return _Context(self._pages)

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None
    ) -> None:
        return None


class FakeImage:
    """Screenshot stand-in that writes a tiny file."""

    def save(self, path: Path, format: str) -> None:
        path.write_bytes(b"\x89PNG fake")
