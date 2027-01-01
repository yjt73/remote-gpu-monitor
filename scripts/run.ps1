param([switch]$Check, [switch]$Desktop)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
try {
    & "$PSScriptRoot\setup.ps1" -NoShortcut
    $app = Join-Path $root 'monitor\app.py'
    if ($Desktop -and !$Check) {
        Start-Process -FilePath "$root\.venv\Scripts\pythonw.exe" -WorkingDirectory $root -ArgumentList '-E "monitor\app.py"'
    } else {
        $options = @()
        if ($Check) { $options += '--check' }
        & "$root\.venv\Scripts\python.exe" -E $app @options
        if ($LASTEXITCODE) { throw "GPU Monitor exited with code $LASTEXITCODE." }
    }
} catch {
    if ($Desktop) {
        [void](New-Object -ComObject WScript.Shell).Popup($_.Exception.Message, 0, 'GPU Monitor', 16)
    }
    throw
}
