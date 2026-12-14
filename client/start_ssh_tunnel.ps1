# Open a Windows SSH tunnel using client/.env. Keep this window open; Ctrl+C stops it.
[CmdletBinding()]
param(
    [string]$EnvFile,
    [switch]$CheckConfig
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Run this script in Windows PowerShell.' }
if (-not $EnvFile) { $EnvFile = Join-Path $PSScriptRoot '.env' }

function Read-TunnelEnv {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Configuration not found: $Path. Copy .env.example to .env and fill in SSH settings."
    }
    $settings = @{}
    $lineNumber = 0
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $lineNumber++
        if ($line -match '^\s*(#|$)') { continue }
        if ($line -notmatch '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            throw "Invalid .env assignment at line $lineNumber."
        }
        $name = $Matches[1]
        $value = $Matches[2].Trim()
        if ($value.StartsWith('"') -or $value.StartsWith("'")) {
            if ($value -notmatch '^(["''])(.*?)\1\s*(?:#.*)?$') {
                throw "Unclosed quoted value at .env line $lineNumber."
            }
            $value = $Matches[2]
        } else {
            $value = ($value -replace '\s+#.*$', '').TrimEnd()
        }
        # Values are literal data, never PowerShell expressions or shell commands.
        $settings[$name] = $value
    }
    return $settings
}

function Get-Setting {
    param([hashtable]$Settings, [string]$Name, [string]$Default = '')
    if ($Settings.ContainsKey($Name)) { return [string]$Settings[$Name] }
    return $Default
}

function Get-Port {
    param([hashtable]$Settings, [string]$Name, [string]$Default)
    $value = Get-Setting $Settings $Name $Default
    $portValue = 0
    if ($value -notmatch '^\d+$' -or -not [int]::TryParse($value, [ref]$portValue) -or
        $portValue -lt 1 -or $portValue -gt 65535) {
        throw "$Name must be an integer between 1 and 65535."
    }
    return $portValue
}

function Quote-NativeArgument {
    param([string]$Value)
    # Windows argv quoting, including quotes and trailing backslashes.
    return '"' + ($Value -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Test-LocalPort {
    param([int]$Port)
    $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    return @($listeners | Where-Object { $_.Port -eq $Port }).Count -gt 0
}

$settings = Read-TunnelEnv $EnvFile
$sshHostName = Get-Setting $settings 'SSH_HOST'
$sshUserName = Get-Setting $settings 'SSH_USER'
$remoteHostName = Get-Setting $settings 'SSH_REMOTE_HOST' '127.0.0.1'
$sshPort = Get-Port $settings 'SSH_PORT' '22'
$localPort = Get-Port $settings 'SSH_LOCAL_PORT' '8000'
$remotePort = Get-Port $settings 'SSH_REMOTE_PORT' '8000'
$sshPassword = Get-Setting $settings 'SSH_PASSWORD'
$identityFile = Get-Setting $settings 'SSH_IDENTITY_FILE'
foreach ($entry in @(@('SSH_HOST', $sshHostName), @('SSH_REMOTE_HOST', $remoteHostName))) {
    if ($entry[1] -notmatch '^[A-Za-z0-9][A-Za-z0-9.-]*$') {
        throw "$($entry[0]) must be an IPv4 address or DNS hostname."
    }
}
if ($sshUserName -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*$') {
    throw 'SSH_USER is required and must be a plain SSH username.'
}
if ($identityFile) {
    if (-not [System.IO.Path]::IsPathRooted($identityFile)) {
        $identityFile = Join-Path (Split-Path -Parent (Resolve-Path -LiteralPath $EnvFile).Path) $identityFile
    }
    if (-not (Test-Path -LiteralPath $identityFile -PathType Leaf)) {
        throw 'SSH_IDENTITY_FILE does not point to an existing private key file.'
    }
    $identityFile = (Resolve-Path -LiteralPath $identityFile).Path
}

$sshExe = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
if (-not (Test-Path -LiteralPath $sshExe -PathType Leaf)) {
    throw 'Windows OpenSSH Client is not installed. Enable it in Windows Optional Features.'
}
$forward = "127.0.0.1:${localPort}:${remoteHostName}:${remotePort}"
$endpoint = "http://127.0.0.1:${localPort}/v1/chat/completions"
Write-Host "SSH: ${sshUserName}@${sshHostName}:${sshPort}"
Write-Host "Forward: 127.0.0.1:${localPort} -> ${remoteHostName}:${remotePort}"
Write-Host "MODEL_API_URL=$endpoint"
if ($sshPassword) { Write-Host 'Authentication: password from .env' }
else { Write-Host 'Authentication: private key / SSH agent (non-interactive)' }
if ($CheckConfig) {
    Write-Host 'Configuration valid. No connection opened.'
    return
}
if (Test-LocalPort $localPort) {
    $owner = @(Get-NetTCPConnection -State Listen -LocalPort $localPort -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique)
    throw "Local port $localPort is already in use (PID: $($owner -join ', ')). Keep the existing tunnel, or stop its process before retrying; alternatively change SSH_LOCAL_PORT and MODEL_API_URL in .env."
}

$sshArguments = @(
    '-N', '-T',
    '-o', 'StrictHostKeyChecking=accept-new',
    '-o', 'ExitOnForwardFailure=yes',
    '-o', 'ServerAliveInterval=30',
    '-o', 'ServerAliveCountMax=3',
    '-o', 'ConnectTimeout=15',
    '-o', 'NumberOfPasswordPrompts=1',
    '-L', $forward, '-p', [string]$sshPort
)
if ($identityFile) { $sshArguments += @('-i', $identityFile, '-o', 'IdentitiesOnly=yes') }
if ($sshPassword) { $sshArguments += @('-o', 'PreferredAuthentications=password,keyboard-interactive') }
else { $sshArguments += @('-o', 'BatchMode=yes') }
$sshArguments += "${sshUserName}@${sshHostName}"

$startInfo = New-Object System.Diagnostics.ProcessStartInfo
$startInfo.FileName = $sshExe
$startInfo.Arguments = ($sshArguments | ForEach-Object { Quote-NativeArgument $_ }) -join ' '
$startInfo.UseShellExecute = $false
$startInfo.CreateNoWindow = $true
$startInfo.RedirectStandardInput = $true
if ($sshPassword) {
    $startInfo.EnvironmentVariables['SSH_ASKPASS'] = Join-Path $PSScriptRoot 'ssh_askpass.bat'
    $startInfo.EnvironmentVariables['SSH_ASKPASS_REQUIRE'] = 'force'
    # Only the SSH child and its askpass helper receive the password; never argv.
    $startInfo.EnvironmentVariables['LUMINE_TUNNEL_SSH_PASSWORD'] = $sshPassword
}

$sshProcess = $null
try {
    Write-Host 'Connecting...'
    $sshProcess = [System.Diagnostics.Process]::Start($startInfo)
    $startInfo.EnvironmentVariables.Remove('LUMINE_TUNNEL_SSH_PASSWORD')
    $sshProcess.StandardInput.Close()
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while (-not $sshProcess.HasExited -and -not (Test-LocalPort $localPort)) {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Timed out waiting for the SSH tunnel to open.' }
        Start-Sleep -Milliseconds 200
    }
    if ($sshProcess.HasExited) { throw "SSH connection failed (exit code $($sshProcess.ExitCode)). See the SSH error above." }
    Write-Host "Tunnel ready (SSH PID $($sshProcess.Id)). Keep this window open. Press Ctrl+C to stop."
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:${localPort}/health" -TimeoutSec 5
        if ($health.status -eq 'ok' -and $health.engine -eq 'sash') {
            Write-Host "Lumine /health: OK; GPU=$($health.gpu); reasoning=$($health.reasoning)"
        } else {
            Write-Warning 'The forwarded service answered, but it did not report a ready Lumine SASH engine.'
        }
    } catch {
        Write-Warning "Tunnel is open, but Lumine /health is unavailable. Start Server on ${remoteHostName}:${remotePort} in the cloud instance, then retry /health."
    }
    while (-not $sshProcess.HasExited) { Start-Sleep -Milliseconds 250 }
    if ($sshProcess.ExitCode -ne 0) { throw "SSH tunnel closed (exit code $($sshProcess.ExitCode)). Run this script again to reconnect." }
} finally {
    if ($null -ne $sshProcess) {
        if (-not $sshProcess.HasExited) {
            $sshProcess.Kill()
            $sshProcess.WaitForExit()
        }
        $sshProcess.Dispose()
    }
    $startInfo.EnvironmentVariables.Remove('LUMINE_TUNNEL_SSH_PASSWORD')
    $sshPassword = $null
    $settings['SSH_PASSWORD'] = $null
}
