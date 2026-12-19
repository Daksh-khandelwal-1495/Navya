# Creates "Navya" shortcuts on the Desktop and in the Start menu.
# They open the Navya window without a console (pythonw), from this project folder so
# .env and data\ are found. Run from anywhere:  & .\scripts\make-shortcuts.ps1

$project = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $project ".venv\Scripts\pythonw.exe"
$icon = Join-Path $project "assets\navya.ico"
if (-not (Test-Path $pythonw)) {
    Write-Error "No virtual environment at $pythonw. Set it up first (see README, Quick start)."
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
$places = @(
    [Environment]::GetFolderPath("Desktop"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "")
)
foreach ($folder in $places) {
    $path = Join-Path $folder "Navya.lnk"
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = "-m navya ui"
    $link.WorkingDirectory = $project
    $link.Description = "Navya - local desktop agent"
    if (Test-Path $icon) { $link.IconLocation = "$icon,0" }
    $link.Save()
    Write-Output "Created $path"
}
