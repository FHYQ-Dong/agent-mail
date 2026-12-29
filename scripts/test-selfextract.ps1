# Load the built WPF application in its actual .NET Framework runtime. Drive the
# real buttons off screen. Never write the operator's PATH or client settings.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Installer, [string]$Screenshots,
      [Parameter(DontShow)][switch]$Isolated)
$ErrorActionPreference = 'Stop'
if (!$Isolated -or $PSVersionTable.PSEdition -ne 'Desktop') {
    $options = @('-Installer', (Resolve-Path -LiteralPath $Installer).Path)
    if ($Screenshots) { $options += @('-Screenshots', $Screenshots) }
    & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -STA -File $PSCommandPath -Isolated @options
    if ($LASTEXITCODE) { throw 'Installer UI smoke test failed' }
    return
}
Add-Type -AssemblyName PresentationFramework,PresentationCore,System.Xaml,WindowsBase
$assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Installer).Path))
$version = (Get-Item -LiteralPath $Installer).VersionInfo.ProductVersion
$base = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$test = Join-Path $base ("am-gui-" + [guid]::NewGuid().ToString('N'))
$target = Join-Path $test ("Agent Mail " + [char]0x6D4B + [char]0x8BD5)
$registry = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment')
$rawPath = [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
$oldPath = $registry.GetValue('Path', $null, $rawPath)
[Threading.SynchronizationContext]::SetSynchronizationContext([Windows.Threading.DispatcherSynchronizationContext]::new())
function New-InstallerWindow([string]$Locale, [string]$ExpectedLocation) {
    [Threading.Thread]::CurrentThread.CurrentUICulture = [Globalization.CultureInfo]::GetCultureInfo($Locale)
    $view = [AgentMail.Setup.UI]::CreateWindow()
    if ($ExpectedLocation -and $view.FindName('Location').Text -ne $ExpectedLocation) {
        throw "Unexpected default installation folder for $Locale"
    }
    $view.FindName('Location').Text = $target
    $view.FindName('AddPath').IsChecked = $false
    return $view
}
function Save-InstallerView([string]$Name) {
    $panel = $view.Content
    $box = $view.FindName('Location')
    try {
        if ($Screenshots) { $box.Text = 'D:\Apps\Agent Mail' }
        $panel.Measure([Windows.Size]::new(560,[double]::PositiveInfinity))
        $height = [int][math]::Ceiling($panel.DesiredSize.Height)
        $panel.Arrange([Windows.Rect]::new(0,0,560,$height))
        $panel.UpdateLayout()
        foreach ($id in 'Heading','Location','Browse','Dismiss','Primary') {
            $element = $view.FindName($id)
            if ($element.Visibility -eq 'Collapsed') { continue }
            $origin = $element.TranslatePoint([Windows.Point]::new(0,0),$panel)
            if ($element.ActualWidth -le 0 -or $element.ActualHeight -le 0 -or
                $origin.X -lt 0 -or $origin.Y -lt 0 -or
                $origin.X + $element.ActualWidth -gt 561 -or $origin.Y + $element.ActualHeight -gt $height + 1) {
                throw "$Name layout clipped the $id control"
            }
        }
        if (!$Screenshots) { return }
        $bitmap = [Windows.Media.Imaging.RenderTargetBitmap]::new(560,$height,96,96,[Windows.Media.PixelFormats]::Pbgra32)
        $bitmap.Render($panel)
    } finally {
        $box.Text = $target
    }
    $pixel = [byte[]]::new(4)
    $bitmap.CopyPixels([Windows.Int32Rect]::new(8,8,1,1),$pixel,4,0)
    if (!$pixel[3]) { throw "Blank installer preview: $Name. Capture screenshots with an active desktop." }
    $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
    $file = [IO.File]::Create((Join-Path $Screenshots "$Name.png"))
    try { $encoder.Save($file) } finally { $file.Dispose() }
}
function Invoke-InstallButton {
    if ($view.FindName('AddPath').IsChecked) { throw 'Refusing to update user PATH during a test' }
    if ($view.FindName('Location').Text -notin $test,$target) { throw 'Not a test directory' }
    $button = $view.FindName('Primary')
    $button.RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
    $deadline = [datetime]::UtcNow.AddSeconds(30)
    while (!$button.IsEnabled) {
        if ([datetime]::UtcNow -gt $deadline) { throw 'Installer did not finish' }
        $view.Dispatcher.Invoke([Windows.Threading.DispatcherPriority]::Background, [Action]{})
        Start-Sleep -Milliseconds 25
    }
}
function Assert-InstallerHeading([string]$Expected) {
    $actual = $view.FindName('Heading').Text
    if ($actual -ne $Expected) { throw "$actual - $($view.FindName('Details').Text)" }
}
try {
    [IO.Directory]::CreateDirectory($test) | Out-Null
    if ($Screenshots) { [IO.Directory]::CreateDirectory($Screenshots) | Out-Null }
    $env:USERPROFILE = $test
    $env:HOME = $test
    $env:PATH = $test
    $env:SCOOP = Join-Path $test 'scoop'
    $env:APPDATA = $env:LOCALAPPDATA = $test
    $env:CODEX_HOME = Join-Path $test 'codex'
    $env:CLAUDE_CONFIG_DIR = Join-Path $test 'claude'
    $env:DSH_HOME = $null
    $env:AGENT_MAIL_DATA = $null
    $defaultDir = Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)) 'Agent Mail'
    $view = New-InstallerWindow 'zh-CN' $defaultDir
    if (!$view.FindName('Browse').IsEnabled) { throw 'Missing directory picker' }
    Save-InstallerView 'zh'
    $view.FindName('Dismiss').RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
    if (Test-Path -LiteralPath $target) { throw 'Cancel wrote files' }
    $view = New-InstallerWindow 'en-US' $defaultDir
    Save-InstallerView 'en'
    $view.FindName('Location').Text = $test
    [IO.File]::WriteAllText((Join-Path $test 'keep.txt'),'unrelated')
    Invoke-InstallButton
    Assert-InstallerHeading 'Could not install'
    if ((Test-Path -LiteralPath (Join-Path $test 'agent-mail.exe')) -or
         [IO.File]::ReadAllText((Join-Path $test 'keep.txt')) -ne 'unrelated') { throw 'Overwrote unrelated folder' }
    $view.FindName('Location').Text = $target
    Invoke-InstallButton
    Assert-InstallerHeading 'Installed, setup incomplete'
    if (!$view.FindName('Details').Text.Contains('No supported client')) { throw 'Unexpected no-client diagnostic' }
    Save-InstallerView 'no-clients'
    $exe = Join-Path $target 'agent-mail.exe'
    if ((& $exe --version) -ne "agent-mail $version") { throw 'Wrong version installed' }
    foreach ($file in 'LICENSE','agent-mail-codex.exe','deepseek/index.mjs','deepseek/bridge.mjs','deepseek/cordis.patch.yml') {
        if (!(Test-Path -LiteralPath (Join-Path $target $file) -PathType Leaf)) { throw "Missing $file" }
    }
    $env:DSH_HOME = Join-Path $test 'dsh'
    [IO.Directory]::CreateDirectory($env:CODEX_HOME) | Out-Null
    [IO.File]::WriteAllText((Join-Path $env:CODEX_HOME 'config.toml'), "# isolated test")
    # Simulate only the Claude CLI boundary. No sign-in, network or real account.
    $env:AM_TEST_BIN = $exe
    $env:AM_TEST_DATA = Join-Path $target 'data'
    @'
@echo off
if not "%~1 %~2 %~3 %~4 %~5 %~6"=="mcp add --scope user mail --" exit /b 10
if not "%~7"=="%AM_TEST_BIN%" exit /b 11
if not "%~8"=="--data-dir" exit /b 12
if not "%~9"=="%AM_TEST_DATA%" exit /b 13
shift
if not "%~9"=="channel" exit /b 14
echo ok>"%USERPROFILE%\claude.called"
'@ | Set-Content -LiteralPath (Join-Path $test 'claude.cmd') -Encoding Ascii
    Invoke-InstallButton
    Assert-InstallerHeading 'Installation complete'
    if (!(Test-Path -LiteralPath (Join-Path $test 'claude.called'))) { throw 'Missing Claude registration' }
    Save-InstallerView 'done'
    $config = [IO.File]::ReadAllText((Join-Path $env:CODEX_HOME 'config.toml'))
    if (!$config.Contains('session_mail') -or !$config.Replace('\\','\').Contains($exe)) { throw 'Wrong Codex path' }
    $patch = Join-Path $env:DSH_HOME 'profiles/web/cordis.patch.yml'
    $saved = [IO.File]::ReadAllText($patch)
    foreach ($key in 'name','binary','database') {
        $record = [regex]::Match($saved,"(?m)^\s+$key\s*:\s*(.+)$")
        if (!$record.Success) { throw "Missing DSH $key" }
        $actual = $record.Groups[1].Value | ConvertFrom-Json
        $expected = @{name='deepseek/index.mjs'; binary='agent-mail.exe'; database='data/agent-mail.sqlite3'}[$key]
        if ([IO.Path]::GetFullPath($actual) -ne (Join-Path $target $expected)) { throw "Wrong DSH $key path" }
    }
    if (!$saved.Contains('autoBind: true')) { throw 'Missing DSH binding' }
    $sample = Join-Path $target 'data/keep.txt'
    [IO.File]::WriteAllText($sample,'fixture')
    $view.Close()
    $env:PATH = "$target;$test"
    $env:AGENT_MAIL_DATA = Join-Path $test 'private-data'
    $view = [AgentMail.Setup.UI]::CreateWindow()
    if ($view.FindName('Location').Text -ne $target -or $view.FindName('AddPath').IsChecked -or
        !$view.FindName('Subtitle').Text.Contains($env:AGENT_MAIL_DATA)) { throw 'Missed previous installation or data location' }
    $view.Close()
    $env:AGENT_MAIL_DATA = $null
    $view = New-InstallerWindow 'en-US'
    # Lock the second replacement to exercise rollback of the first one.
    [IO.File]::WriteAllText($exe, 'previous version')
    $locked = [IO.File]::OpenRead((Join-Path $target 'agent-mail-codex.exe'))
    try {
        Invoke-InstallButton
        Assert-InstallerHeading 'Could not install'
        if ([IO.File]::ReadAllText($exe) -ne 'previous version' -or
            [IO.File]::ReadAllText($sample) -ne 'fixture' -or
            (Get-ChildItem -LiteralPath $target -Force -Filter '.am-stage-*')) { throw 'Rollback failed' }
    } finally { $locked.Dispose() }
    $conflict = $saved.Replace('autoBind: true','autoBind: false')
    [IO.File]::WriteAllText($patch, $conflict)
    Invoke-InstallButton
    Assert-InstallerHeading 'Installed, setup incomplete'
    if (!$view.FindName('Details').Text.Contains('Kept unchanged') -or
        [IO.File]::ReadAllText($patch) -ne $conflict) { throw 'Did not preserve conflicting settings' }
    [IO.File]::WriteAllText($patch, $saved)
    Invoke-InstallButton
    Assert-InstallerHeading 'Installation complete'
    if ([IO.File]::ReadAllText($sample) -ne 'fixture' -or [IO.File]::ReadAllText($patch) -ne $saved) { throw 'Reinstall changed data or duplicated setup' }
    if ($registry.GetValue('Path', $null, $rawPath) -cne $oldPath) { throw 'Changed PATH' }
    $type = $assembly.GetType('AgentMail.Setup.Install')
    $path = $type::AppendPath('%USERPROFILE%\bin', $target)
    if ($path -ne "%USERPROFILE%\bin;$target" -or $type::AppendPath($path, $target) -ne $path) { throw 'PATH merge failed' }
    Write-Host "PASS $version GUI layout, cancel, unrelated files, Unicode path, no clients, retry, Codex/DSH, Claude stub, rollback, conflict, reinstall, PATH merge"
} finally {
    $registry.Dispose()
    if ($view) { $view.Close() }
    $resolved = (Get-Item -LiteralPath $test -Force).FullName
    if ($resolved -eq $test -and (Split-Path $resolved -Parent) -eq $base.TrimEnd('\') -and
        (Split-Path $resolved -Leaf) -match '^am-gui-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    } else { throw 'Unexpected test directory. Refusing cleanup.' }
}
