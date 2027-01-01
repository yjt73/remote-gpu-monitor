param(
    [switch]$Installer,
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$SigningThumbprint,
    [ValidatePattern('^https?://[a-zA-Z0-9./:_-]+$')]
    [string]$TimestampUrl
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$exe = Join-Path $root 'dist\local\GPU-Monitor\GPU-Monitor.exe'
if ($SigningThumbprint -or $TimestampUrl) {
    if (!$Installer -or !$SigningThumbprint -or !$TimestampUrl) {
        throw 'Signing requires -Installer, -SigningThumbprint and -TimestampUrl.'
    }
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$SigningThumbprint"
    if (!$certificate.HasPrivateKey -or $certificate.NotAfter -le (Get-Date)) {
        throw 'A valid code signing certificate with a private key is required.'
    }
    $signTool = (Get-Command signtool.exe -CommandType Application).Source
    $signArgs = @('sign', '/sha1', $SigningThumbprint, '/fd', 'SHA256', '/tr', $TimestampUrl, '/td', 'SHA256')
}
if ($Installer) {
    $compiler = Join-Path $root 'build\tools\Inno\ISCC.exe'
    if (!(Test-Path -LiteralPath $compiler)) {
        $compiler = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    }
    if (!$compiler) { $compiler = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe' }
    if (!(Test-Path -LiteralPath $compiler)) {
        $compiler = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Inno Setup 6\ISCC.exe'
    }
    if (!(Test-Path -LiteralPath $compiler)) { throw 'Install Inno Setup 6 or add ISCC.exe to PATH.' }
}
& "$PSScriptRoot\setup.ps1" -NoShortcut
Push-Location -LiteralPath $root
try {
    $version = & $python -E -c "import sys; sys.path.insert(0,'monitor'); from updates import VERSION; print(VERSION)"
    if ($LASTEXITCODE -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid application version.' }
    & $python -E -m PyInstaller --log-level WARN --noconfirm --distpath dist/local --workpath build/local GPU-Monitor.spec
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath $exe)) { throw 'PyInstaller failed.' }
    if ($Installer) {
        $compilerArgs = @("/DAppVersion=$version")
        if ($SigningThumbprint) {
            & $signTool @signArgs $exe
            if ($LASTEXITCODE) { throw 'Signing failed.' }
            & $signTool verify /pa /tw $exe
            if ($LASTEXITCODE) { throw 'Signature check failed.' }
            $compilerArgs += "/DSigningThumbprint=$SigningThumbprint"
            $compilerArgs += '/Srelease=$q' + $signTool + '$q ' + ($signArgs -join ' ') + ' $f'
        }
        & $compiler /Q @compilerArgs (Join-Path $PSScriptRoot 'GPU-Monitor.iss')
        if ($LASTEXITCODE) { throw 'Inno Setup failed.' }
        if ($SigningThumbprint) {
            & $signTool verify /pa /tw 'dist\local\GPU-Monitor-Setup-x64.exe'
            if ($LASTEXITCODE) { throw 'Installer signature check failed.' }
        }
    }
} finally {
    Pop-Location
}
Write-Output $exe
