# Run from PowerShell 7 with uv sync --locked already completed.
[CmdletBinding()]
param(
    [ValidateSet('Core','Relay','Docker','Clients','VSCode','Wrangler','All')]
    [string[]] $Suite = @('Core'),
    [string] $Workerd,
    [string] $Wrangler,
    [string] $Report,
    [string] $NodeVersion = '24.18.1'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$results = [System.Collections.Generic.List[object]]::new()
function Invoke-MailVerification {
    param([string] $Label, [string[]] $CommandLine)
    Write-Host "---- $Label"
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $code = 1
    try {
        $program = $CommandLine[0]
        $parameters = $CommandLine[1..($CommandLine.Count-1)]
        & $program @parameters
        $code = $LASTEXITCODE
    } catch {
        Write-Warning $_.Exception.Message
    } finally {
        $timer.Stop()
        $results.Add([pscustomobject]@{test=$Label; exitCode=$code; seconds=[math]::Round($timer.Elapsed.TotalSeconds,2)})
    }
}
function Test-MailSuite {
    param([string] $Name)
    return $Suite -contains 'All' -or $Suite -contains $Name
}
if ($Report) {
    $Report = [IO.Path]::GetFullPath($Report, (Get-Location).Path)
    if (Test-Path -LiteralPath $Report) {throw 'Choose a new report file'}
}
$originalPath = $env:Path
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if ((Test-MailSuite 'Relay') -or (Test-MailSuite 'Clients') -or (Test-MailSuite 'VSCode')) {
        if (-not $Workerd -or -not (Test-Path -LiteralPath $Workerd -PathType Leaf)) {
            throw 'Pass -Workerd with an existing workerd executable'
        }
        $Workerd = (Resolve-Path -LiteralPath $Workerd).Path
    }
    if (Test-MailSuite 'Wrangler') {
        if (-not $Wrangler -or -not (Test-Path -LiteralPath $Wrangler -PathType Leaf)) {
            throw 'Pass -Wrangler with a local wrangler/bin/wrangler.js'
        }
        $node = fnm exec "--using=$NodeVersion" node -p 'process.execPath'
        if ($LASTEXITCODE -ne 0 -or -not $node) {throw 'Select an installed Node version with -NodeVersion'}
        $env:Path = (Split-Path -Parent $node) + [IO.Path]::PathSeparator + $originalPath
    }
    $uv = @('uv','run','--locked','--offline')
    $py = $uv + 'python'
    if (Test-MailSuite 'Core') {
        Invoke-MailVerification 'lock' @('uv','lock','--check','--offline')
        Invoke-MailVerification 'lint' ($uv + @('ruff','check','src','tests','scripts','worker','docker'))
        Invoke-MailVerification 'python' ($py + @('-m','unittest','discover','-s','tests','-q'))
        Invoke-MailVerification 'bun' @('bun','test','worker/relay.test.mjs','./tests/test_dsh.test.mjs')
        Invoke-MailVerification 'wheel' @('uv','build','--wheel','--offline')
    }
    if (Test-MailSuite 'Relay') {
        foreach ($module in 'worker.probe','worker.e2e','worker.member_probe','worker.push_probe','scripts.device_live','scripts.invite_live') {
            Invoke-MailVerification $module ($py + @('-m',$module,'--workerd',$Workerd))
        }
    }
    if (Test-MailSuite 'Docker') {
        foreach ($mode in 'static','dynamic','multi','codex') {
            $cmd = $py + 'docker/lab.py'
            if ($mode -ne 'static') { $cmd += "--$mode" }
            Invoke-MailVerification "docker-$mode" $cmd
        }
    }
    if (Test-MailSuite 'Clients') {
        foreach ($module in 'scripts.codex_pair','scripts.relay_codex') {
            Invoke-MailVerification $module ($py + @('-m',$module,'--workerd',$Workerd))
        }
        Invoke-MailVerification 'codex-claude' ($py + @('scripts/claude_live.py','--workerd',$Workerd))
        Invoke-MailVerification 'dsh-claude' ($py + @('scripts/dsh_claude_live.py','--workerd',$Workerd,'--watch'))
    }
    if (Test-MailSuite 'VSCode') {
        Invoke-MailVerification 'VS Code sidebar' ($uv + @('--with','playwright','python','-m','scripts.vscode_native','--workerd',$Workerd,'--file-config','--expand'))
    }
    if (Test-MailSuite 'Wrangler') {
        Invoke-MailVerification 'Wrangler local' ($py + @('-m','worker.wrangler_probe','--wrangler',$Wrangler))
    }
    $results | Format-Table -AutoSize
    if ($Report) {
        $summary = [pscustomobject]@{completedUTC=[DateTime]::UtcNow.ToString('o'); suites=$Suite; results=$results}
        $summary | ConvertTo-Json -Depth 4 | Out-File -LiteralPath $Report -NoClobber -Encoding utf8
    }
    if (-not $results.Count -or ($results | Where-Object exitCode -ne 0)) {exit 1}
} finally {
    Pop-Location
    $env:Path = $originalPath
}
