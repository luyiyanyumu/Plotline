param(
    [string]$RuntimeRoot,
    [string]$OutputDirectory,
    [string]$Version
)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).ProviderPath
if (-not $Version) {
    $Version = [string](Get-Content -LiteralPath (Join-Path $workspace 'package.json') -Raw -Encoding UTF8 | ConvertFrom-Json).version
}
if ($Version -notmatch '^(\d+\.\d+\.\d+)(?:-[A-Za-z0-9.-]+)?$') { throw 'Invalid release version.' }
$assemblyVersion = $Matches[1] + '.0'
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $workspace 'dist/installers' }
$OutputDirectory = [IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($OutputDirectory)).FullName
$installer = Join-Path $OutputDirectory ("Plotline-Rust-Setup-" + $Version + "-win-x64.exe")
if (-not $RuntimeRoot) {
    $previous = Get-ChildItem -LiteralPath $OutputDirectory -File -Filter 'Plotline-Rust-Setup-*-win-x64.exe' |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if ($previous) { $RuntimeRoot = $previous.FullName }
    else {
        $programs = Join-Path $env:LOCALAPPDATA 'Programs'
        $RuntimeRoot = @((Join-Path $programs 'PlotlineRust'), (Join-Path $programs 'Code-agent')) |
            Where-Object { (Test-Path -LiteralPath (Join-Path $_ 'installation-manifest.json') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $_ 'runtimes/language-tools.json') -PathType Leaf) } | Select-Object -First 1
    }
    if (-not $RuntimeRoot) { throw 'Specify -RuntimeRoot with a full Rust desktop EXE, distribution payload ZIP, or staged runtime directory.' }
}
$runtime = (Resolve-Path -LiteralPath $RuntimeRoot).ProviderPath
$csc = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) { throw '.NET Framework 4.8 compiler was not found.' }
$python = Join-Path $workspace '.venv/Scripts/python.exe'
$crate = Join-Path $workspace 'rust-agent'
& cargo build --release --locked --manifest-path (Join-Path $crate 'Cargo.toml') --target-dir (Join-Path $crate 'target')
if ($LASTEXITCODE -ne 0) { throw 'Rust engine build failed.' }
& npm.cmd --prefix (Join-Path $workspace 'web') run build
if ($LASTEXITCODE -ne 0) { throw 'Workbench frontend build failed.' }

$token = [Guid]::NewGuid().ToString('N')
$scratch = [IO.Directory]::CreateDirectory((Join-Path $workspace ('.tmp/rust-setup-' + $token))).FullName
$candidate = Join-Path $OutputDirectory ('.plotline-rust-setup-' + $token + '.partial.exe')
$launcher = Join-Path $scratch 'Plotline Rust.exe'
$uninstaller = Join-Path $scratch 'Plotline Rust Uninstall.exe'
$icon = Join-Path $scratch 'installer.ico'
$archive = Join-Path $scratch 'runtime.zip'
$assemblyInfo = Join-Path $scratch 'AssemblyInfo.cs'
. (Join-Path $PSScriptRoot 'append-windows-payload.ps1')
try {
    & (Join-Path $PSScriptRoot 'build-launcher-exe.ps1') -Root $workspace -OutputPath $launcher -IconOutputPath $icon -RustInstalled -ReleaseVersion $Version
    if ($LASTEXITCODE -ne 0) { throw 'Installed Rust launcher build failed.' }

    $assemblySource = @"
using System.Reflection;
[assembly: AssemblyProduct("Plotline Rust")]
[assembly: AssemblyTitle("Plotline Rust Setup")]
[assembly: AssemblyVersion("$assemblyVersion")]
[assembly: AssemblyFileVersion("$assemblyVersion")]
[assembly: AssemblyInformationalVersion("$Version")]
"@
    $sources = Join-Path $workspace 'desktop/installer'
    $common = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/utf8output',
        '/define:PLOTLINE_RUST_INSTALLER', ('/win32manifest:' + (Join-Path $sources 'app.manifest')), ('/win32icon:' + $icon),
        '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Drawing.dll',
        '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll')
    $sharedSources = @((Join-Path $sources 'Uninstall.cs'), $assemblyInfo)
    [IO.File]::WriteAllText($assemblyInfo, $assemblySource.Replace('Plotline Rust Setup', 'Plotline Rust Uninstall'))
    & $csc @common '/main:CodeAgent.Installer.UninstallProgram' ('/out:' + $uninstaller) @sharedSources
    if ($LASTEXITCODE -ne 0) { throw 'Rust uninstaller build failed.' }
    [IO.File]::WriteAllText($assemblyInfo, $assemblySource)
    & $csc @common '/main:CodeAgent.Installer.SetupProgram' ('/out:' + $candidate) '/reference:System.IO.Compression.dll' '/reference:System.IO.Compression.FileSystem.dll' @sharedSources (Join-Path $sources 'Program.cs') (Join-Path $sources 'PayloadSource.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Rust setup build failed.' }

    & $python (Join-Path $PSScriptRoot 'pack_rust_desktop.py') --runtime-root $runtime --output $archive --installed-binaries $scratch --release-version $Version
    if ($LASTEXITCODE -ne 0) { throw 'Rust installation payload build failed.' }
    $payload = Add-AppendedPayload -ExecutablePath $candidate -ArchivePath $archive
    if ([IO.File]::Exists($installer)) {
        [IO.File]::Replace($candidate, $installer, [Management.Automation.Language.NullString]::Value)
    } else { [IO.File]::Move($candidate, $installer) }
    [ordered]@{
        installer = $installer; version = $Version; size = ([IO.FileInfo]$installer).Length
        sha256 = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
        payloadSha256 = $payload.sha256
    } | ConvertTo-Json -Compress
} finally {
    foreach ($generated in @($candidate, $archive, $launcher, $uninstaller, $icon, $assemblyInfo)) {
        if ([IO.File]::Exists($generated)) { [IO.File]::Delete($generated) }
    }
    [IO.Directory]::Delete($scratch)
}
