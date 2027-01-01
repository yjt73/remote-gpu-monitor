param([string]$SigningThumbprint, [string]$TimestampUrl)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
& "$PSScriptRoot\build.ps1" -Installer @PSBoundParameters
Add-Type -AssemblyName System.IO.Compression.FileSystem
$bundle = Join-Path $root 'dist\local\GPU-Monitor'
$exe = Join-Path $bundle 'GPU-Monitor.exe'
$runtime = Join-Path $bundle '_internal'
$probe = Join-Path $runtime 'probe.py'
if (!(Test-Path -LiteralPath $exe -PathType Leaf) -or !(Test-Path -LiteralPath $probe -PathType Leaf)) {
    throw 'Build output missing.'
}
if ((Get-FileHash -LiteralPath $probe).Hash -ne (Get-FileHash -LiteralPath (Join-Path $root 'monitor\probe.py')).Hash) {
    throw 'The bundled probe is out of date.'
}

$output = Join-Path $root 'dist\local\GPU-Monitor-windows-x64.zip'
$temporary = "$output.tmp"
$archive = [IO.Compression.ZipFile]::Open($temporary, [IO.Compression.ZipArchiveMode]::Create)
try {
    try {
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive, (Join-Path $root 'LICENSE'), 'LICENSE', [IO.Compression.CompressionLevel]::Optimal)
        $files = @(Get-Item -LiteralPath $exe)
        $files += Get-ChildItem -LiteralPath $runtime -File -Recurse -Force
        foreach ($file in $files) {
            $relative = $file.FullName.Substring($bundle.Length + 1).Replace('\', '/')
            $sslPolicy = $relative -ceq '_internal/codex-rejected-cas.pem' -and
                (Get-FileHash -LiteralPath $file.FullName).Hash -eq 'C916CE1B14ED8CA69E9B5C9FAB22799A900DD610D6D4EC9B1347F4FD48E53718'
            if (!$sslPolicy -and $file.Name -match '\.(png|jpe?g|log|ini|env|key|pem|pfx|sqlite3?|db|lnk)$') {
                throw "Unexpected file in release: $relative"
            }
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive, $file.FullName, "bin/$relative", [IO.Compression.CompressionLevel]::Optimal)
        }
    } finally {
        $archive.Dispose()
    }
    Move-Item -LiteralPath $temporary -Destination $output -Force
} finally {
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary }
}
Get-FileHash -LiteralPath $output -Algorithm SHA256
