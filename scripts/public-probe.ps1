# Run from the repository root with PowerShell 7 on Windows.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9.-]+$')][string]$Domain,
    [string]$Exe = 'native/target/release/agent-mail.exe',
    [string]$Codex,
    [string]$LinuxArchive,
    [string]$LinuxAddress,
    [switch]$CreateProbeTenant
)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Windows DPAPI required' }
$Exe = (Resolve-Path -LiteralPath $Exe).Path
$root = Join-Path $env:LOCALAPPDATA 'AgentMail/operations'
$path = Join-Path $root "$Domain.probe.xml"
$arguments = @('run','--offline','--locked','python','-u','-m','scripts.public_probe',
               '--domain',$Domain,'--exe',$Exe)
if ($Codex) {
    $arguments += @('--codex',(Resolve-Path -LiteralPath $Codex).Path)
}
if ($LinuxArchive) {
    $arguments += @('--linux-archive',(Resolve-Path -LiteralPath $LinuxArchive).Path)
    if ($LinuxAddress) { $arguments += @('--linux-address',$LinuxAddress) }
}
if (!(Test-Path -LiteralPath $path)) {
    if (!$CreateProbeTenant) { throw 'Initial run requires -CreateProbeTenant. This reserves one tenant.' }
    $key = Import-Clixml -LiteralPath (Join-Path $root "$Domain.operator.xml")
    $operator = ConvertFrom-SecureString -SecureString $key -AsPlainText
    try {
        $result = Invoke-RestMethod -Uri "https://$Domain/manage/signup" -Method Post -Body '{}' -ContentType application/json -Headers @{Authorization="Bearer $operator"} -MaximumRedirection 0 -TimeoutSec 20
        if ($result.tenant -cnotmatch '^web-[a-f0-9]{32}$' -or $result.owner -cnotmatch '^[a-zA-Z0-9_-]{43}$') {
            throw 'Invalid signup response'
        }
        $secure = ConvertTo-SecureString -String $result.owner -AsPlainText -Force
        [pscredential]::new($result.tenant,$secure) | Export-Clixml -LiteralPath $path -NoClobber
        Write-Host 'Dedicated test tenant created. Self-registration policy unchanged.'
    } finally {
        $operator = $null
        $result = $null
    }
}
$cred = Import-Clixml -LiteralPath $path
if ($cred -isnot [pscredential]) { throw 'Expected DPAPI-protected test tenant' }
# Only the dedicated tenant key crosses stdin. No key in argv or inherited environment.
($cred.UserName + ' ' + $cred.GetNetworkCredential().Password) | uv @arguments
if ($LASTEXITCODE) { throw "Public test failed (exit $LASTEXITCODE)" }
