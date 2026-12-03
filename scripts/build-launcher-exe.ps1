param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputPath,
    [string]$SdkDirectory,
    [string]$IconOutputPath,
    [string]$RustPayloadZip,
    [switch]$RustInstalled,
    [string]$ReleaseVersion
)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath $Root).ProviderPath
if ($RustInstalled -and $RustPayloadZip) { throw 'Choose one Rust launcher layout: installed or portable.' }
$product = if ($RustPayloadZip -or $RustInstalled) { 'Plotline Rust' } else { 'Plotline' }
if (-not $OutputPath) {
    if ($RustInstalled) { throw 'Pass the installed launcher staging location with -OutputPath.' }
    $fileName = if ($RustPayloadZip) { 'Plotline Rust.exe' } else { 'Code-agent.exe' }
    $OutputPath = Join-Path $workspace $fileName
}
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)
$sdkVersion = '1.0.4258.31'
if (-not $SdkDirectory) { $SdkDirectory = Join-Path $env:USERPROFILE ('.nuget\packages\microsoft.web.webview2\' + $sdkVersion) }
if (-not (Test-Path -LiteralPath (Join-Path $SdkDirectory 'lib\net462\Microsoft.Web.WebView2.WinForms.dll'))) {
    $SdkDirectory = Join-Path $workspace ('.tmp\desktop-sdk\' + $sdkVersion)
    [void][System.IO.Directory]::CreateDirectory($SdkDirectory)
    $archive = Join-Path $SdkDirectory 'sdk.zip'
    Invoke-WebRequest -Uri ('https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/' + $sdkVersion + '/microsoft.web.webview2.' + $sdkVersion + '.nupkg') -OutFile $archive -UseBasicParsing
    Expand-Archive -LiteralPath $archive -DestinationPath $SdkDirectory -Force
}
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) { throw '.NET Framework 4.8 compiler was not found.' }
$scratch = Join-Path $workspace ('.tmp\desktop-build\' + [Guid]::NewGuid().ToString('N'))
[void][System.IO.Directory]::CreateDirectory($scratch)
$core = Join-Path $SdkDirectory 'lib\net462\Microsoft.Web.WebView2.Core.dll'
$forms = Join-Path $SdkDirectory 'lib\net462\Microsoft.Web.WebView2.WinForms.dll'
$loader = Join-Path $SdkDirectory 'runtimes\win-x64\native\WebView2Loader.dll'
foreach ($file in @($core, $forms, $loader)) { if (-not (Test-Path -LiteralPath $file)) { throw ('Missing SDK input: ' + $file) } }

# Convert the existing product mark to a multi-resolution Windows icon.
Add-Type -AssemblyName System.Drawing
$source = [System.Drawing.Image]::FromFile((Join-Path $workspace 'web\public\brand\code-agent-mark.png'))
$images = @()
try {
    foreach ($size in @(16, 24, 32, 48, 64, 128, 256)) {
        $bitmap = New-Object System.Drawing.Bitmap($size, $size)
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $graphics.DrawImage($source, 0, 0, $size, $size)
            $memory = New-Object System.IO.MemoryStream
            try { $bitmap.Save($memory, [System.Drawing.Imaging.ImageFormat]::Png); $images += ,@($size, $memory.ToArray()) }
            finally { $memory.Dispose() }
        } finally { $graphics.Dispose(); $bitmap.Dispose() }
    }
} finally { $source.Dispose() }
$iconPath = Join-Path $scratch 'launcher.ico'
$iconStream = [System.IO.File]::Create($iconPath)
$writer = New-Object System.IO.BinaryWriter($iconStream)
try {
    $writer.Write([UInt16]0); $writer.Write([UInt16]1); $writer.Write([UInt16]$images.Count)
    $offset = 6 + 16 * $images.Count
    foreach ($image in $images) {
        $width = if ($image[0] -eq 256) { 0 } else { $image[0] }
        $writer.Write([byte]$width); $writer.Write([byte]$width); $writer.Write([byte]0); $writer.Write([byte]0)
        $writer.Write([UInt16]1); $writer.Write([UInt16]32); $writer.Write([UInt32]$image[1].Length); $writer.Write([UInt32]$offset)
        $offset += $image[1].Length
    }
    foreach ($image in $images) { $writer.Write([byte[]]$image[1]) }
} finally { $writer.Dispose(); $iconStream.Dispose() }

$temporaryExe = Join-Path $scratch 'Code-agent Launcher.exe'
$version = if ($ReleaseVersion) { $ReleaseVersion } else { (Get-Content -LiteralPath (Join-Path $workspace 'package.json') -Raw | ConvertFrom-Json).version }
if ($version -notmatch '^(\d+\.\d+\.\d+)(?:-[A-Za-z0-9.-]+)?$') { throw 'Invalid package version.' }
$assemblyVersion = $Matches[1] + '.0'
$assemblyInfo = Join-Path $scratch 'AssemblyInfo.cs'
$assemblySource = @"
using System.Reflection;
[assembly: AssemblyTitle("$product")]
[assembly: AssemblyProduct("$product")]
[assembly: AssemblyDescription("$product desktop workbench")]
[assembly: AssemblyVersion("$assemblyVersion")]
[assembly: AssemblyFileVersion("$assemblyVersion")]
[assembly: AssemblyInformationalVersion("$version")]
"@
[System.IO.File]::WriteAllText($assemblyInfo, $assemblySource, (New-Object System.Text.UTF8Encoding($false)))
$arguments = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/utf8output',
    ('/out:' + $temporaryExe), ('/win32icon:' + $iconPath),
    '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll',
    ('/reference:' + $core), ('/reference:' + $forms),
    ('/resource:' + $core + ',CodeAgent.WebView2.Core.dll'),
    ('/resource:' + $forms + ',CodeAgent.WebView2.WinForms.dll'),
    ('/resource:' + $loader + ',CodeAgent.WebView2Loader.dll'),
    ('/resource:' + (Join-Path $workspace 'web\public\brand\code-agent-mark.png') + ',CodeAgent.StartupMark.png'),
    ('/resource:' + (Join-Path $SdkDirectory 'LICENSE.txt') + ',CodeAgent.WebView2.LICENSE.txt'),
    ('/resource:' + (Join-Path $SdkDirectory 'NOTICE.txt') + ',CodeAgent.WebView2.NOTICE.txt'))
$manifest = Join-Path $workspace 'desktop\launcher\app.manifest'
if (Test-Path -LiteralPath $manifest) { $arguments += '/win32manifest:' + $manifest }
$arguments += Join-Path $workspace 'desktop\launcher\Program.cs'
$arguments += Join-Path $workspace 'desktop\launcher\NativeResponseBody.cs'
$arguments += Join-Path $workspace 'desktop\launcher\StartupSurface.cs'
if ($RustInstalled) {
    $arguments += '/define:PLOTLINE_RUST;PLOTLINE_RUST_INSTALLED'
} elseif ($RustPayloadZip) {
    $payloadFile = (Resolve-Path -LiteralPath $RustPayloadZip).ProviderPath
    $digestFile = Join-Path $scratch 'portable-payload.sha256'
    $payloadHash = (Get-FileHash -LiteralPath $payloadFile -Algorithm SHA256).Hash.ToLowerInvariant()
    [System.IO.File]::WriteAllText($digestFile, $payloadHash, [System.Text.Encoding]::ASCII)
    $arguments += @('/define:PLOTLINE_RUST', '/reference:System.IO.Compression.dll',
        ('/resource:' + $digestFile + ',Plotline.RustPayload.sha256'),
        (Join-Path $workspace 'desktop\installer\PayloadSource.cs'),
        (Join-Path $workspace 'desktop\launcher\RustPayload.cs'))
}
$arguments += $assemblyInfo
& $csc @arguments
if ($LASTEXITCODE -ne 0) { throw 'Native launcher compilation failed.' }
$outputDirectory = [System.IO.Path]::GetDirectoryName($OutputPath)
[void][System.IO.Directory]::CreateDirectory($outputDirectory)
if ($RustPayloadZip) {
    . (Join-Path $PSScriptRoot 'append-windows-payload.ps1')
    # Keep the PE small and publish the entire verified overlay in one rename.
    # Staging beside the destination also supports cross-volume output paths.
    $candidate = Join-Path $outputDirectory ('.plotline-' + [Guid]::NewGuid().ToString('N') + '.partial')
    try {
        [IO.File]::Copy($temporaryExe, $candidate)
        $null = Add-AppendedPayload -ExecutablePath $candidate -ArchivePath $payloadFile -ExpectedSha256 $payloadHash
        if ([IO.File]::Exists($OutputPath)) {
            foreach ($process in [Diagnostics.Process]::GetProcessesByName([IO.Path]::GetFileNameWithoutExtension($OutputPath))) {
                try {
                    if ([String]::Equals($process.MainModule.FileName, $OutputPath, [StringComparison]::OrdinalIgnoreCase)) {
                        throw "The desktop EXE is running. Close it or choose another output path: $OutputPath"
                    }
                } finally { $process.Dispose() }
            }
            [IO.File]::Replace($candidate, $OutputPath, [Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($candidate, $OutputPath)
        }
    } finally {
        if ([IO.File]::Exists($candidate)) { [IO.File]::Delete($candidate) }
    }
} else {
    Copy-Item -LiteralPath $temporaryExe -Destination $OutputPath -Force
}
if ($IconOutputPath) {
    Copy-Item -LiteralPath $iconPath -Destination ([System.IO.Path]::GetFullPath($IconOutputPath)) -Force
}
$exeStream = [System.IO.File]::OpenRead($OutputPath)
$sha = [System.Security.Cryptography.SHA256]::Create()
try { $digest = [BitConverter]::ToString($sha.ComputeHash($exeStream)).Replace('-', '').ToLowerInvariant() }
finally { $sha.Dispose(); $exeStream.Dispose() }
$metadata = [ordered]@{
    executable = $OutputPath; size = (Get-Item -LiteralPath $OutputPath).Length
    sha256 = $digest
    webView2Sdk = $sdkVersion; architecture = 'win-x64'; subsystem = 'Windows GUI'
}
$metadata | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $scratch 'build.json') -Encoding UTF8
$metadata | ConvertTo-Json -Compress
