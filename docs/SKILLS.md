# Navya skills

Navya has a general brain (the agent, its built-in tools and built-in skills for files, web,
apps, screen, time and WhatsApp). **Skills** plug in knowledge for particular apps and
behaviours without changing Navya's code.

## What a skill is

A folder `skills/<name>/` (or under `NAVYA_SKILLS_DIR`) with a `skill.toml` and, optionally,
a `playbook.md`. It contains **no code**. It can:

- **trigger** on phrases in a request (`triggers`), so its instructions and tools are offered;
- give the AI **instructions** (`playbook`) for that app or behaviour;
- choose which **existing tools** the AI may use for it (`tools`);
- add **apps** (`[[apps]]`): a program name (`app.exe`) or a Microsoft Store app id
  (`shell:AppsFolder\<id>`), the programs that own its windows, and whether clicking and
  typing are allowed (`allow_input`, default false = view only);
- define **recipes** (`[[recipes]]`): fixed sequences of existing tool steps with
  `{parameters}`, offered to the AI as `recipe.<skill>.<recipe>`.

See `skills/quick-note` (a recipe) and `skills/clock` (a Store app with recipes).

## Safety rules (enforced when a skill loads)

- Only tools Navya already has; never `policy.*` tools. Recipes have at most 10 steps.
- Apps can never be shells, script hosts or system tools (PowerShell, Command Prompt,
  Registry Editor, File Explorer, Task Manager and similar), cannot redefine built-in apps,
  and must name the program that owns their windows. Store apps launch by app id, never
  through a shell.
- Every recipe step goes through the same policy, approvals, dry run and audit log as any
  other step. Values the AI fills into `{parameters}` must still come from the user's request
  where a tool requires it; values written in the recipe itself are trusted configuration.
- A skill does nothing until you **enable** it. `navya skills enable <name>` lists exactly
  what it grants and asks first. Enabling records a fingerprint of the skill's files; if they
  change, the skill is switched off until you enable it again.

## Commands

```powershell
navya skills list            # installed skills: enabled, disabled, changed or invalid
navya skills show clock      # everything a skill can do
navya skills enable clock    # review and enable
navya skills disable clock
```

## Learning an app

Open the app, then run `navya skills learn "<window title>"`. Navya reads the window's
controls and writes a draft `skills/<name>/skill.toml`: the Start-menu launch id, the
program that owns the window, the buttons and text fields it saw, and an `expect` list
for smoke tests. Window-frame buttons and anything that looks like your content (dates,
file names, numbers) are left out. Shells, system tools, browsers and private windows are
never learned, and an existing skill folder is never overwritten. Review the draft, add
recipes if useful, then `navya skills enable <name>`.

Drafts included here: `sticky-notes`, `media-player`, `vlc-media-player` (disabled until you
enable them). Microsoft To Do exposed no usable controls, so it has no skill.

## Smoke tests on real apps

`navya smoke` opens each built-in app and every skill app, waits for its controls, checks
the `expect` list, and closes only the windows it opened. Last run: 7/7 passed.

## Writing one

1. Copy `skills/clock` to `skills/<your-app>` and rename `name` to match the folder.
2. Find control names: open the app, then `navya call desktop.inspect_window --args "{\"window_title\": \"<title>\"}"`
   after enabling a first version that only adds the app.
3. Write the playbook with the exact control names, add recipes for common actions,
   and enable the final version.
4. Add an eval task (`src/navya/evals/tasks.py`) for the behaviour if it matters.

Python-code skills (new tools) are not supported yet: they need a code-signing or
trusted-publisher model first.
