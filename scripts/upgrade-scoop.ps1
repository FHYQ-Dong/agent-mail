#Requires -Version 7.0
# Local ZIP upgrade for a per-user Scoop installation with a stable current shim.
[CmdletBinding()]
param(
    [string]$ScoopRoot = $(if ($env:SCOOP) { $env:SCOOP } else { Join-Path $HOME 'scoop' }),
    [string]$MigrateLoginFrom
)
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath $ScoopRoot).FullName
$app = Join-Path $root 'apps\agent-mail'
$current = Join-Path $app 'current'
$data = Join-Path $current 'data'
$persist = Join-Path $root 'persist\agent-mail\data'
$exe = Join-Path $current 'agent-mail.exe'
$manifestPath = Join-Path $PSScriptRoot 'agent-mail.json'
$manifest = Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json
$version = $manifest.version
if ($version -notmatch '^\d+\.\d+\.\d+(-dev\.\d+)?$' -or $manifest.bin -ne 'agent-mail.exe' -or $manifest.persist -ne 'data') {
    throw 'Unexpected Agent Mail manifest'
}
$archive = Join-Path $PSScriptRoot "agent-mail-$version-windows-x64.zip"
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $manifest.architecture.'64bit'.hash) {
    throw 'Package hash mismatch'
}
function Get-MailJunction([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.LinkType -ne 'Junction') { throw "Expected junction: $Path" }
    return $item.ResolvedTarget
}
function Get-MailVersion([string]$Path) {
    $v = & $Path --version
    if ($LASTEXITCODE -or $v -notmatch '^agent-mail (\d+\.\d+\.\d+(-dev\.\d+)?)$') { throw "Bad executable: $Path" }
    return $Matches[1]
}
function Invoke-MailManager([string]$Program, [string]$Action) {
    $result = & $Program --data-dir $persist manager $Action
    if ($LASTEXITCODE) { throw "Manager $Action failed" }
    return ($result | ConvertFrom-Json).running
}
$oldDir = Get-MailJunction $current
$old = Get-MailVersion $exe
if ($oldDir -ne (Join-Path $app $old) -or (Get-MailJunction $data) -ne $persist) { throw 'Unexpected installation layout' }
if ((Get-Content -Raw -LiteralPath (Join-Path $root 'shims\agent-mail.shim')).Trim() -ne ('path = "'+$exe+'"')) {
    throw 'Expected Scoop shim pointing at current'
}
if ($old -eq $version) { Write-Host "Already on $version"; return }
if ([semver]$old -gt [semver]$version) { throw 'Refusing downgrade' }
$dest = Join-Path $app $version
if (Test-Path -LiteralPath $dest) { throw "Existing version directory: $dest" }
$meta = if (Test-Path -LiteralPath "$current\scoop-install.json") {'scoop-'} else {''}
$install = Join-Path $current ($meta+'install.json')
if ((Get-Content -Raw -LiteralPath $install | ConvertFrom-Json).architecture -ne '64bit') { throw 'Expected x64 installation' }
$uid = [guid]::NewGuid().ToString('N')
$backup = Join-Path $root "persist\agent-mail-backups\$old-$uid"
$newLink = Join-Path $app ".next-$uid"
$previous = Join-Path $app ".previous-$uid"
$login = $null
if ($MigrateLoginFrom) {
    $shell = New-Object -ComObject WScript.Shell
    $startup = [Environment]::GetFolderPath('Startup')
    $matchesLogin = @(Get-ChildItem -LiteralPath $startup -Filter 'Agent Mail Manager *.lnk' -File | Where-Object {
        $shortcut = $shell.CreateShortcut($_.FullName)
        $shortcut.Description -ceq 'Agent Mail Manager (login v1)' -and
        $shortcut.TargetPath -eq $MigrateLoginFrom -and
        $shortcut.Arguments -ceq ('--data-dir "'+$data+'" manager start')
    })
    if ($matchesLogin.Count -ne 1) { throw 'Expected exactly one matching managed login shortcut' }
    $login = $matchesLogin[0].FullName
}
New-Item -ItemType Directory -Path $backup | Out-Null
Write-Host "Backup: $backup"
if ($login) { Copy-Item -LiteralPath $login -Destination "$backup\login.lnk" }
$stage = Join-Path $app ".stage-$uid"
New-Item -ItemType Directory -Path $stage | Out-Null
Expand-Archive -LiteralPath $archive -DestinationPath $stage
$tool = Join-Path $stage 'agent-mail.exe'
if ((Get-MailVersion $tool) -ne $version -or (Test-Path -LiteralPath "$stage\data")) { throw 'Unexpected ZIP layout' }
Copy-Item -LiteralPath $install -Destination (Join-Path $stage ($meta+'install.json'))
Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $stage ($meta+'manifest.json'))
New-Item -ItemType Junction -Path "$stage\data" -Target $persist | Out-Null
if (Test-Path -LiteralPath "$persist\agent-mail.sqlite3") {
    & $tool --data-dir $persist manager snapshot "$backup\agent-mail.sqlite3"
    if ($LASTEXITCODE) { throw 'Snapshot failed' }
}
Get-ChildItem -LiteralPath $persist -File -Filter 'agent-mail.sqlite3.*' |
    Where-Object { $_.Name -match '\.(device|json)$' } |
    Copy-Item -Destination $backup
$running = Invoke-MailManager $tool 'status'
$switched = $false
$loginChanged = $false
try {
    Rename-Item -LiteralPath $stage -NewName $version
    $tool = Join-Path $dest 'agent-mail.exe'
    New-Item -ItemType Junction -Path $newLink -Target $dest | Out-Null
    if ($running -and (Invoke-MailManager $tool 'stop')) { throw 'Manager did not stop' }
    if ((Get-MailJunction $current) -ne $oldDir) { throw 'Concurrent update' }
    Rename-Item -LiteralPath $current -NewName (Split-Path $previous -Leaf)
    try {
        Rename-Item -LiteralPath $newLink -NewName 'current'
        $switched = $true
    } catch {
        Rename-Item -LiteralPath $previous -NewName 'current'
        throw
    }
    if ((Get-MailVersion $exe) -ne $version -or (Get-MailJunction $data) -ne $persist) { throw 'Switch verification failed' }
    if ($login) {
        $link = $shell.CreateShortcut($login)
        $link.TargetPath = $exe
        $loginChanged = $true
        $link.Save()
        $check = $shell.CreateShortcut($login)
        if ($check.TargetPath -ne $exe -or $check.Arguments -cne ('--data-dir "'+$data+'" manager start')) {
            throw 'Shortcut verification failed'
        }
    }
    if ($running -and !(Invoke-MailManager $exe 'start')) { throw 'Manager restart failed' }
    if ((Invoke-MailManager $exe 'status') -ne $running) { throw 'Manager state mismatch' }
} catch {
    if ($loginChanged) { Copy-Item -LiteralPath "$backup\login.lnk" -Destination $login -Force }
    if ($switched -and (Get-MailJunction $current) -eq $dest) {
        Rename-Item -LiteralPath $current -NewName (Split-Path $newLink -Leaf)
        Rename-Item -LiteralPath $previous -NewName 'current'
    }
    if ((Get-MailJunction $current) -eq $oldDir -and $tool -eq (Join-Path $dest 'agent-mail.exe')) {
        if ((Test-Path -LiteralPath $newLink) -and (Get-MailJunction $newLink) -eq $dest) {
            [IO.Directory]::Delete($newLink,$false)
        }
        Rename-Item -LiteralPath $dest -NewName ".failed-$uid"
    }
    if ($running) {
        $restore = if ($MigrateLoginFrom) { $MigrateLoginFrom } else { $exe }
        # Older managers can inherit unrelated pipes from the calling PowerShell.
        $process = Start-Process -FilePath $restore -WindowStyle Hidden -PassThru -ArgumentList ('--data-dir "'+$persist+'" manager start')
        if (!$process.WaitForExit(15000) -or $process.ExitCode -or !(Invoke-MailManager $restore 'status')) {
            throw "Could not restore previous Manager. Backup: $backup"
        }
    }
    throw
}
if ((Get-MailJunction $previous) -eq $oldDir) { [IO.Directory]::Delete($previous,$false) }
Write-Host "Agent Mail $old -> $version. Manager running: $running. Reload existing hosts to use the new binary."
