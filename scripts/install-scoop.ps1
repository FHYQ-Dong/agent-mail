# Keep this file beside the generated manifest and zip. No remote publication required.
[CmdletBinding()]
param([switch]$AutoSetup)
$ErrorActionPreference='Stop'
function Invoke-AgentMailClientSetup([string]$RootPath) {
    $binary = Join-Path $RootPath 'apps/agent-mail/current/agent-mail.exe'
    Write-Host 'Configuring detected clients. Online wake may consume model quota.'
    & $binary setup --auto
    if ($LASTEXITCODE) {
        throw 'Agent Mail is installed. Client setup was incomplete. Review the errors above and retry agent-mail setup --auto.'
    }
}
$root = if ($env:SCOOP) { $env:SCOOP } else { Join-Path $HOME 'scoop' }
if (Test-Path -LiteralPath (Join-Path $root 'apps/agent-mail/current/agent-mail.exe')) {
    & (Join-Path $PSScriptRoot 'upgrade-scoop.ps1') -ScoopRoot $root
    if ($AutoSetup) { Invoke-AgentMailClientSetup $root }
    return
}
$manifest=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'agent-mail.json') -Raw | ConvertFrom-Json
if ($manifest.version -notmatch '^\d+\.\d+\.\d+(-dev\.\d+)?$') { throw 'Invalid version' }
$file=Join-Path $PSScriptRoot "agent-mail-$($manifest.version)-windows-x64.zip"
$entry=$manifest.architecture.'64bit'
if ((Get-FileHash $file -Algorithm SHA256).Hash -ne $entry.hash) { throw 'Package hash mismatch' }
$entry.url=([uri]$file).AbsoluteUri
$temp=New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))
$local=Join-Path $temp.FullName 'agent-mail.json'
try {
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $local -Encoding utf8NoBOM
    # A different local build may have the same version and file URL.
    scoop install --no-cache --no-update-scoop $local
    if ($LASTEXITCODE) { throw 'Scoop installation failed' }
} finally {
    Remove-Item -LiteralPath $local -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $temp.FullName -ErrorAction SilentlyContinue
}
if ($AutoSetup) { Invoke-AgentMailClientSetup $root }
