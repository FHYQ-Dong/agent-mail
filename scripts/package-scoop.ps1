# Run from the repository root. Pass an HTTPS release base to generate a hosted manifest.
param([string]$ReleaseBase, [switch]$SkipBuild,
      [ValidateSet('auto','msvc','gnu')][string]$Toolchain='auto')
$ErrorActionPreference = 'Stop'
if (!$SkipBuild) {
    $prior = $env:RUSTFLAGS
    try {
        $vswhere = "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe"
        $msvc = if (Test-Path $vswhere) {
            & $vswhere -products '*' -latest -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find 'VC/Tools/MSVC/*/bin/Hostx64/x64/link.exe' | Select-Object -First 1
        }
        if ($Toolchain -eq 'auto') { $Toolchain = if ($msvc) { 'msvc' } else { 'gnu' } }
        Write-Host "Rust Windows x64 toolchain: $Toolchain"
        if ($Toolchain -eq 'msvc') {
            if (!$msvc) { throw 'Install MSVC x64 tools and Windows SDK via Visual Studio Installer' }
            $env:RUSTFLAGS = "-Ctarget-feature=+crt-static"
            $oldLinker = $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER
            try {
                $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER = $msvc
                cargo +stable-x86_64-pc-windows-msvc build --release --locked --manifest-path native/Cargo.toml
            } finally { $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER = $oldLinker }
        } else {
            $env:RUSTFLAGS = '-C link-self-contained=yes'
            cargo +stable-x86_64-pc-windows-gnu build --release --locked --manifest-path native/Cargo.toml
        }
        if ($LASTEXITCODE) { throw 'Rust build failed' }
    } finally { $env:RUSTFLAGS = $prior }
}
$exe = (Resolve-Path native/target/release/agent-mail.exe).Path
$version = (& $exe --version).Split(' ')[-1]
if ($version -notmatch '^\d+\.\d+\.\d+(-dev\.\d+)?$') { throw 'Invalid version' }
$dest = (New-Item -ItemType Directory -Path dist/scoop -Force).FullName
$archive = "agent-mail-$version-windows-x64.zip"
$file = Join-Path $dest $archive
$launcher = Join-Path (Split-Path $exe) 'agent-mail-codex.exe'
Copy-Item -LiteralPath $exe -Destination $launcher -Force
Compress-Archive -LiteralPath $exe,$launcher,'plugins/deepseek','LICENSE' -DestinationPath $file -Force
$url = ([uri]$file).AbsoluteUri
if ($ReleaseBase) {
    if ($ReleaseBase -notmatch '^https://') { throw 'Use an HTTPS release base' }
    $url = $ReleaseBase.TrimEnd('/') + '/' + $archive
}
@{
    version=$version
    description='Agent Mail CLI, TUI, MCP, encrypted sync and optional Codex wake launcher'
    license='MIT'
    homepage='https://github.com/FHYQ-Dong/agent-mail'
    architecture=@{'64bit'=@{url=$url;hash=(Get-FileHash $file -Algorithm SHA256).Hash.ToLowerInvariant()}}
    bin='agent-mail.exe'
    persist='data'
    notes='Preview with agent-mail setup or use agent-mail setup --auto. Online sessions wake by default and may consume model quota.'
} | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $dest 'agent-mail.json') -Encoding utf8NoBOM
Copy-Item scripts/install-scoop.ps1,scripts/upgrade-scoop.ps1 $dest -Force
Write-Host "Package $file"
& (Join-Path $PSScriptRoot 'package-selfextract.ps1') -PackageDirectory $dest
