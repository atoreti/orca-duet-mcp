<#
.SYNOPSIS
  Puts keep_running.py into the Windows Task Scheduler, takes it out again, or shows the plan.

.DESCRIPTION
  Without -Install and without -Uninstall this script registers nothing: it prints what -Install would
  register and ends. That is also what -DryRun does, whatever else is given.

  -Install registers ONE task for the user who runs this script. The task runs keep_running.py when that
  user logs on and then every minute. keep_running.py looks at the port and starts the server only when
  nothing listens there. No administrator rights are asked for and none are needed.

  -Uninstall removes that task and nothing else. The server, its settings and its key stay as they are.

  Do not install this when the computer already has something that starts the server again
  (two keepers for one port only get in each other's way).

  This file is plain ASCII on purpose: Windows PowerShell 5.1 reads a file without a byte order mark
  as ANSI.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File autostart\windows-task.ps1
  Shows the plan. Registers nothing.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File autostart\windows-task.ps1 -Install -Worktree "path:C:/src/app"

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File autostart\windows-task.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$DryRun,
    [ValidateRange(1, 65535)][int]$Port = 8791,
    [string]$BindHost = "127.0.0.1",
    # The Python that has the pinned packages. Default: the virtual environment next to server.py.
    [string]$Python = "",
    [string]$Config = "",
    # The Orca worktree the terminal tab is made in (as `orca terminal create --worktree` takes it).
    [string]$Worktree = "",
    [ValidateSet("orca", "plain")][string]$StartIn = "orca",
    [string]$TaskName = "orca-duet-mcp keep running"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

if ($Install -and $Uninstall) {
    Write-Output "Give -Install or -Uninstall, not both. Nothing was changed."
    exit 2
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$keeper = Join-Path $here "keep_running.py"
if (-not $Python) { $Python = Join-Path $root ".venv\Scripts\python.exe" }

# pythonw.exe has no window, so nothing flashes on the screen every minute.
$runner = $Python
$windowless = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
if (Test-Path -LiteralPath $windowless) { $runner = $windowless }

function Quote([string]$text) {
    if ($text -match '[\x00-\x1f"]') { throw "A path or value holds a quote or a control character: nothing was changed." }
    return '"' + $text + '"'
}

$words = @((Quote $keeper), "--host", (Quote $BindHost), "--port", "$Port", "--python", (Quote $Python),
           "--start-in", $StartIn)
if ($Config) { $words += @("--config", (Quote $Config)) }
if ($Worktree) { $words += @("--worktree", (Quote $Worktree)) }
$arguments = $words -join " "
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

Write-Output "Task name : $TaskName"
Write-Output "Runs as   : the user who runs this script (only while logged on; no administrator rights)"
Write-Output "When      : at logon, then every minute"
Write-Output "Program   : $runner"
Write-Output "Arguments : $arguments"

if ($Uninstall) {
    if ($DryRun) {
        Write-Output "Dry run: -Uninstall would remove the task named above. Nothing was changed."
        exit 0
    }
    $found = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $found) {
        Write-Output "There is no task with that name. Nothing was changed."
        exit 0
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed the task. The server, its settings and its key were not touched."
    exit 0
}

foreach ($path in @($keeper, $Python)) {
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Output "Not found: $path"
        Write-Output "Nothing was registered."
        exit 1
    }
}

# These three only build objects in memory. Nothing is registered by them.
$action = New-ScheduledTaskAction -Execute $runner -Argument $arguments -WorkingDirectory $root
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
$everyMinute = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

if ($DryRun -or -not $Install) {
    Write-Output "Nothing was registered. Run again with -Install to register this task, with -Uninstall to remove it."
    exit 0
}

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atLogon, $everyMinute) `
    -Settings $settings -Principal $principal `
    -Description "Starts the orca-duet MCP server when nothing listens on port $Port." | Out-Null
Write-Output "Registered. To remove it: run this script with -Uninstall."
exit 0
