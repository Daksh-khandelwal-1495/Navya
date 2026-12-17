from __future__ import annotations

import pytest

from navya.observe import describe_data


@pytest.mark.parametrize(
    "data, expected",
    [
        ({"windows": [{"title": "Untitled - Writer", "process": "writer.exe", "control": "needs approval"}]},
         "Untitled - Writer (writer.exe, needs approval)"),
        ({"under_pointer": {"name": "Bold", "control_type": "Button", "window_title": "Untitled - Writer"},
          "front_window": "Untitled - Writer"}, "Bold (Button) in 'Untitled - Writer'"),
        ({"under_pointer": {"private": True}, "front_window": "x"}, "a private window"),
        ({"window_title": "Untitled - Writer", "process": "writer.exe",
          "controls": [{"name": "Document", "control_type": "Edit"}]}, "window 'Untitled - Writer'"),
        ({"granted": "writer", "window_title": "Untitled - Writer"}, "may now click and type in 'Untitled - Writer'"),
        ({"clicked_text": "Preview"}, "clicked text: Preview"),
    ],
)
def test_new_tool_results_are_described_not_reported_as_done(data: dict, expected: str) -> None:
    text = describe_data(data)
    assert expected in text and text != "done"
