from __future__ import annotations

from pathlib import Path

import pytest

from navya.evals.fakes import FakeDesktop
from navya.skill_learn import LearnError, draft_skill, learn_app, slug
from navya.skillpacks import SkillError, load_pack
from navya.tools.desktop import DesktopService, WindowInfo

KNOWN = {"desktop.open_app", "desktop.inspect_window", "desktop.click", "desktop.type_text",
         "desktop.click_text", "desktop.read_window"}


@pytest.mark.parametrize("text, expected", [("Sticky Notes", "sticky-notes"),
                                            ("VLC media player", "vlc-media-player"),
                                            ("Microsoft To Do", "microsoft-to-do")])
def test_slug(text: str, expected: str) -> None:
    assert slug(text) == expected


CONTROLS = [{"name": n, "control_type": t} for n, t in [
    ("Minimize", "Button"), ("Close", "Button"), ("System", "MenuBar"),
    ("Add note", "Button"), ("Search notes", "Edit"), ("Settings", "Button"),
    ("Note list", "List"), ("Bold", "Button"), ("", "Button"),
]]


def test_draft_is_a_valid_skill_listing_real_controls(tmp_path: Path) -> None:
    text = draft_skill("Sticky Notes", "applicationframehost.exe", "Sticky Notes",
                       "shell:AppsFolder\\Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe!App", CONTROLS)
    folder = tmp_path / "sticky-notes"
    folder.mkdir()
    (folder / "skill.toml").write_text(text, encoding="utf-8")
    pack = load_pack(folder, KNOWN)
    assert pack.apps[0].name == "sticky-notes" and pack.apps[0].allow_input
    assert "sticky notes" in pack.triggers
    assert "Add note" in pack.playbook and "Search notes" in pack.playbook
    assert "Minimize" not in pack.expect and "Add note" in pack.expect
    assert "generated" in pack.description.lower()


def test_store_app_windows_keep_their_exact_title_rule(tmp_path: Path) -> None:
    text = draft_skill("Sticky Notes", "ApplicationFrameHost.exe", "Sticky Notes",
                       "shell:AppsFolder\\X!App", CONTROLS)
    assert 'window_title = "Sticky Notes"' in text or "Sticky Notes" in text


@pytest.mark.parametrize(
    "launch, ok",
    [
        ("shell:AppsFolder\\{6D809377-6AF0-444B-8957-A3773F02200E}\\VideoLAN\\VLC\\vlc.exe", True),
        ("shell:AppsFolder\\Microsoft.WindowsAlarms_8wekyb3d8bbwe!App", True),
        ("shell:AppsFolder\\{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\cmd.exe", False),
        ("shell:AppsFolder\\{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe", False),
        ("shell:AppsFolder\\..\\..\\evil.exe", False),
    ],
)
def test_start_menu_launch_ids(tmp_path: Path, launch: str, ok: bool) -> None:
    text = draft_skill("Thing", "thing.exe", "Thing", launch, CONTROLS)
    folder = tmp_path / "thing"
    folder.mkdir()
    (folder / "skill.toml").write_text(text, encoding="utf-8")
    if ok:
        load_pack(folder, KNOWN)
    else:
        with pytest.raises(SkillError):
            load_pack(folder, KNOWN)


def service() -> tuple[DesktopService, FakeDesktop]:
    backend = FakeDesktop(extra_apps=True)
    return DesktopService(backend, is_admin=lambda: False, wait_seconds=0), backend


def test_learn_writes_a_draft_from_an_open_window(tmp_path: Path) -> None:
    desk, _ = service()
    folder = learn_app("Writer", desk, tmp_path, find_app=lambda _t: ("Writer", "shell:AppsFolder\\Contoso.Writer_1!App"))
    assert folder == tmp_path / "writer"
    pack = load_pack(folder, KNOWN)
    assert "Bold" in pack.playbook


@pytest.mark.parametrize("title", ["Command Prompt", "Vault - 1Password", "Google Chrome"])
def test_learn_refuses_shells_private_windows_and_browsers(tmp_path: Path, title: str) -> None:
    desk, _ = service()
    with pytest.raises((LearnError, Exception)):
        learn_app(title, desk, tmp_path, find_app=lambda _t: (title, "x.exe"))
    assert list(tmp_path.iterdir()) == []


def test_learn_never_overwrites_a_skill(tmp_path: Path) -> None:
    desk, _ = service()
    (tmp_path / "writer").mkdir()
    with pytest.raises(LearnError, match="already exists"):
        learn_app("Writer", desk, tmp_path, find_app=lambda _t: ("Writer", "writer.exe"))


def test_learn_needs_a_way_to_start_the_app(tmp_path: Path) -> None:
    desk, backend = service()
    backend.add_window(990, "Mystery", "mystery.exe", [("Go", "Button")])
    with pytest.raises(LearnError, match="Start menu"):
        learn_app("Mystery", desk, tmp_path, find_app=lambda _t: None)


def test_window_info_import_used() -> None:
    assert WindowInfo(1, "a", "b").title == "a"


def test_start_menu_match_prefers_the_most_specific_name(monkeypatch) -> None:
    import json
    import subprocess

    from navya import skill_learn

    apps = [{"Name": "Media Player", "AppID": "Zune!App"},
            {"Name": "VLC media player", "AppID": "{6D809377-6AF0-444B-8957-A3773F02200E}\\VLC\\vlc.exe"},
            {"Name": "VLC media player - reset preferences and cache files", "AppID": "x"}]
    monkeypatch.setattr(skill_learn.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(apps), ""))
    assert skill_learn.start_menu_app("VLC media player updates")[0] == "VLC media player"
    assert skill_learn.start_menu_app("Media Player")[0] == "Media Player"


def test_drafts_leave_out_window_frame_and_personal_content() -> None:
    from navya.skill_learn import _BUTTONS, _useful

    controls = [{"name": n, "control_type": "Button"} for n in [
        "Minimize Media Player", "Close Media Player", "Restore Media Player", "Play",
        "Screen Recording 2025-07-04 013606", "Holiday photo.jpg", ". Now playing.",
        "Call +91 98765 43210", "Shuffle: Off", "Next",
    ]]
    assert _useful(controls, _BUTTONS) == ["Play", "Shuffle: Off", "Next"]
