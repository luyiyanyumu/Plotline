param(
    [string]$RuntimeRoot,
    [string]$OutputPath
)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).ProviderPath
if (-not $OutputPath) { $OutputPath = Join-Path $workspace 'Plotline Rust 完整版.exe' }
$crate = Join-Path $workspace 'rust-agent'
$python = Join-Path $workspace '.venv\Scripts\python.exe'
$scratch = Join-Path $workspace ('.tmp\rust-portable-' + [Guid]::NewGuid().ToString('N'))
$archive = Join-Path $scratch 'runtime.zip'

& cargo build --release --locked --manifest-path (Join-Path $crate 'Cargo.toml') --target-dir (Join-Path $crate 'target')
if ($LASTEXITCODE -ne 0) { throw 'Rust engine build failed.' }
[void][System.IO.Directory]::CreateDirectory($scratch)
try {
    $packArgs = @((Join-Path $PSScriptRoot 'pack_rust_desktop.py'), '--output', $archive)
    if ($RuntimeRoot) { $packArgs += @('--runtime-root', $RuntimeRoot) }
    & $python @packArgs
    if ($LASTEXITCODE -ne 0) { throw 'Portable runtime packaging failed.' }
    & (Join-Path $PSScriptRoot 'build-launcher-exe.ps1') -Root $workspace -RustPayloadZip $archive -OutputPath $OutputPath
} finally {
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
    if (Test-Path -LiteralPath $scratch) { [System.IO.Directory]::Delete($scratch) }
}
