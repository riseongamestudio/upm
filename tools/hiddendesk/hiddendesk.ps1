[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Exe,
    [string]$Args = '',
    [ValidatePattern('\A[A-Za-z0-9_-]{1,80}\z')][string]$Desktop = 'riseon-hidden',
    [ValidateRange(0,2147483)][int]$TimeoutSec = 0,
    [string]$WorkDir = '',
    [string]$LogDir = (Join-Path ([IO.Path]::GetTempPath()) 'riseon-hiddendesk'),
    [switch]$RootOnly
)
$ErrorActionPreference = 'Stop'
try {
    $exePath = (Resolve-Path -LiteralPath $Exe).ProviderPath
    if (-not $WorkDir) { $WorkDir = Split-Path -Parent $exePath }
    $workPath = (Resolve-Path -LiteralPath $WorkDir).ProviderPath
    $logDirectory = [IO.Path]::GetFullPath($LogDir)
    [IO.Directory]::CreateDirectory($logDirectory) | Out-Null
    $logPath = Join-Path $logDirectory ('run-{0}-{1}.jsonl' -f (Get-Date -Format 'yyyyMMdd-HHmmss-fff'),$PID)
    if (-not ('HiddenDesk.Runner' -as [type])) {
        Add-Type -Path @((Join-Path $PSScriptRoot 'hiddendesk.cs'),(Join-Path $PSScriptRoot 'UnityLifetime.cs')) -ReferencedAssemblies System.Web.Extensions
    }
    $exePath = [HiddenDesk.PathIdentity]::Resolve($exePath)
    $workPath = [HiddenDesk.PathIdentity]::Resolve($workPath)
    $logPath = [HiddenDesk.PathIdentity]::Resolve($logPath)
    Write-Output "Hidden desktop log: $logPath"
    $env:RISEON_UNITY_DESKTOP = $Desktop
    $result = [HiddenDesk.Runner]::Run($exePath,$Args,$Desktop,$TimeoutSec,$workPath,$logPath,(-not $RootOnly.IsPresent))
    Write-Output "Hidden desktop exit code: $result"
    exit $result
} catch {
    Write-Error $_ -ErrorAction Continue
    exit 125
}
