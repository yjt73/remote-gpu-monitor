param([switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$requirements = Join-Path $root 'requirements.txt'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $venv = Join-Path $root '.venv'
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        & py.exe -3.12 -m venv $venv
    } else {
        & python.exe -m venv $venv
    }
    if ($LASTEXITCODE) { throw 'Install Python 3.12 x64 with pip.' }
}
& $python -I -c "import sys,struct; sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)"
if ($LASTEXITCODE) { throw 'Use a Python 3.12 x64 virtual environment.' }

# Only contact the package index if the required versions are missing.
$check = @'
import sys
from importlib.metadata import version, PackageNotFoundError
with open(sys.argv[1], encoding='utf-8-sig') as requirements:
    for line in requirements:
        line = line.strip()
        if line and not line.startswith('#'):
            name, pin = line.split('==')
            try:
                if version(name) != pin:
                    sys.exit(1)
            except PackageNotFoundError:
                sys.exit(1)
'@
& $python -I -c $check $requirements
if ($LASTEXITCODE) {
    & $python -I -m pip install --only-binary=:all: -r $requirements
    if ($LASTEXITCODE) { throw 'Dependency installation failed.' }
}
& $python -I -m pip check
if ($LASTEXITCODE) { throw 'Dependency check failed.' }
if ($NoShortcut) { return }

$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$path = Join-Path $desktop 'GPU Monitor 开发版.lnk'
$target = (Get-Process -Id $PID).Path
$arguments = '-NoProfile -NonInteractive -File "' + (Join-Path $PSScriptRoot 'run.ps1') + '" -Desktop'
$icon = (Join-Path $root 'monitor\gpu-monitor.ico') + ',0'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$link.TargetPath = $target
$link.Arguments = $arguments
$link.WorkingDirectory = $root
$link.WindowStyle = 7
$link.IconLocation = $icon
$link.Save()
$saved = $shell.CreateShortcut($path)
if ($saved.TargetPath -ne $target -or $saved.Arguments -ne $arguments -or
    $saved.WorkingDirectory -ne $root -or $saved.IconLocation.Replace(', ', ',') -ne $icon) {
    throw 'Development shortcut verification failed.'
}
Write-Output $path
