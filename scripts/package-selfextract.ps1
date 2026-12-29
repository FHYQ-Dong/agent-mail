#Requires -Version 7.0
# Embed the exact verified Rust package. The resulting GUI has no dependency on Scoop or PowerShell.
[CmdletBinding()]
param([string]$PackageDirectory = (Join-Path $PSScriptRoot '../dist/scoop'))
$ErrorActionPreference = 'Stop'
$package = (Get-Item -LiteralPath $PackageDirectory).FullName
$manifest = Get-Content -LiteralPath (Join-Path $package 'agent-mail.json') -Raw | ConvertFrom-Json
$version = $manifest.version
if ($version -notmatch '^(\d+\.\d+\.\d+)(?:-dev\.\d+)?$') { throw 'Invalid version' }
$numeric = $Matches[1] + '.0'
$stem = "agent-mail-$version-windows-x64"
$zip = Join-Path $package "$stem.zip"
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash
if ($hash -ne $manifest.architecture.'64bit'.hash) { throw 'Windows ZIP checksum mismatch' }
$fx = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319'
$compiler = Join-Path $fx 'csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'The x64 .NET Framework 4 compiler is required' }
$src = Join-Path $PSScriptRoot 'selfextract'
$dest = (New-Item -ItemType Directory -Path (Join-Path $PSScriptRoot '../dist/windows') -Force).FullName
$installer = Join-Path $dest "$stem-selfextract.exe"
$temp = (New-Item -ItemType Directory -Path (Join-Path $dest ([guid]::NewGuid().ToString('N')))).FullName
try {
    @"
using System.Reflection;
[assembly: AssemblyTitle("Agent Mail Setup")]
[assembly: AssemblyProduct("Agent Mail")]
[assembly: AssemblyVersion("$numeric")]
[assembly: AssemblyInformationalVersion("$version")]
namespace AgentMail.Setup {
    internal static class Build {
        internal const string Version = "$version";
        internal const string Hash = "$hash";
    }
}
"@ | Set-Content -LiteralPath "$temp/Build.cs" -Encoding utf8NoBOM
    # A small multi-resolution envelope icon for Explorer and the window title.
    Add-Type -AssemblyName System.Drawing
    $images = foreach ($size in 16, 24, 32, 48, 64, 128, 256) {
        $image = [Drawing.Bitmap]::new($size, $size)
        $g = [Drawing.Graphics]::FromImage($image)
        $pen = [Drawing.Pen]::new([Drawing.ColorTranslator]::FromHtml('#5CE1CA'), 6)
        $background = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#122D43'))
        $memory = [IO.MemoryStream]::new()
        try {
            $g.SmoothingMode = 'AntiAlias'
            $g.ScaleTransform($size/100, $size/100)
            $g.FillEllipse($background, 0, 0, 100, 100)
            $g.DrawLines($pen, [Drawing.Point[]]@('23,31','23,69','77,69','77,43'))
            $g.DrawLines($pen, [Drawing.Point[]]@('56,31','23,31','50,51','64,41'))
            $g.FillEllipse($pen.Brush, 67, 23, 17, 17)
            $image.Save($memory, [Drawing.Imaging.ImageFormat]::Png)
            [pscustomobject]@{ Size=$size % 256; Bytes=$memory.ToArray() }
        } finally { $memory.Dispose(); $background.Dispose(); $pen.Dispose(); $g.Dispose(); $image.Dispose() }
    }
    $icon = [IO.BinaryWriter]::new([IO.File]::Create("$temp/Setup.ico"))
    try {
        $icon.Write([byte[]]@(0,0,1,0,$images.Count,0))
        $offset = 6 + 16 * $images.Count
        foreach ($im in $images) {
            $icon.Write([byte[]]@($im.Size,$im.Size,0,0,1,0,32,0))
            $icon.Write([int]$im.Bytes.Length)
            $icon.Write([int]$offset)
            $offset += $im.Bytes.Length
        }
        foreach ($im in $images) { $icon.Write([byte[]]$im.Bytes) }
    } finally { $icon.Dispose() }
    $options = @(
        '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', '/utf8output',
        "/out:$temp\Setup.exe", "/win32manifest:$src\app.manifest", "/win32icon:$temp\Setup.ico",
        "/resource:$zip,AgentMail.zip", "/resource:$src\Window.xaml,Window.xaml",
        '/reference:System.IO.Compression.dll', '/reference:System.Windows.Forms.dll', '/reference:System.Xaml.dll',
        "/reference:$fx\WPF\WindowsBase.dll", "/reference:$fx\WPF\PresentationCore.dll",
        "/reference:$fx\WPF\PresentationFramework.dll", "$src\Install.cs", "$src\UI.cs", "$temp\Build.cs"
    )
    & $compiler @options
    if ($LASTEXITCODE) { throw 'Self-extract installer build failed' }
    Move-Item -LiteralPath "$temp/Setup.exe" -Destination $installer -Force
    Write-Host "Installer $installer"
    Write-Host "SHA256 $((Get-FileHash -LiteralPath $installer).Hash.ToLowerInvariant())"
} finally {
    foreach ($name in 'Build.cs','Setup.ico','Setup.exe') {
        Remove-Item -LiteralPath (Join-Path $temp $name) -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath $temp -ErrorAction SilentlyContinue
}
