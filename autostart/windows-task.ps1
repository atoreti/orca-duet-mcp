<#
.SYNOPSIS
  Puts keep_running.py into the Windows Task Scheduler, takes it out again, or shows the plan.

.DESCRIPTION
  Without -Install and without -Uninstall this script registers nothing: it prints what -Install would
  register and ends. That is also what -DryRun does, whatever else is given.

  -Install registers ONE task for the user who runs this script, in a task folder of its own
  (\orca-duet-mcp\), named after the port: "keep-running-8791". The task runs keep_running.py when that
  user logs on and then every minute. keep_running.py looks at the port and starts the server only when
  nothing listens there. No administrator rights are asked for and none are needed.

  The port is not chosen here. keep_running.py reads it from the settings the server itself reads (the
  config file and the ORCA_DUET_* variables), and this script asks keep_running.py for it before anything
  is registered. -Port is only a cross-check: when it is given and the settings of the server name another
  port, nothing is registered and the script says so.

  -Uninstall removes that task and nothing else, and only when the task is one this script made: it is in
  the task folder above, it has the description this script writes, its one action runs the keep_running.py
  next to this file, and its program is the Python of -Python (default: the virtual environment next to
  server.py) or the pythonw.exe beside it. Everything you give is held against the task: -Port (the number
  at the end of the task name), -Config (the file the task was registered with), -Python, and -Worktree and
  -StartIn when they are given. The task must also have the very form -Install writes: it runs as the user
  who runs this script, in the folder of this server, and its arguments are the line -Install builds with
  nothing added, taken out or there twice. When one of these does not fit, nothing is removed and the
  script says what differs.
  It does not read the settings of the server: it looks at what is registered, so it also works after the
  config file was changed or deleted. With one such task, that one is removed; with more than one, say which
  with -Port or -Config. The task is read once more right before it is removed.
  The server, its settings and its key stay as they are. Take the task out BEFORE you stop the server for
  good or delete its files: otherwise the task starts it again within a minute.

  -Config is made a full path before it is used: the task does not run in the folder you call this from.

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
    # Only a cross-check (0 = not given): the port is read from the settings of the server.
    [ValidateRange(0, 65535)][int]$Port = 0,
    # The Python that has the pinned packages. Default: the virtual environment next to server.py.
    [string]$Python = "",
    # The config file of the server (passed on to it as --config). Empty: the server's default.
    [string]$Config = "",
    # The Orca worktree the terminal tab is made in (as `orca terminal create --worktree` takes it).
    [string]$Worktree = "",
    [ValidateSet("orca", "plain")][string]$StartIn = "orca"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

if ($Install -and $Uninstall) {
    Write-Output "Give -Install or -Uninstall, not both. Nothing was changed."
    exit 2
}

# The task folder and the start of the task name are fixed: -Uninstall can only reach a task in this folder.
$TaskPath = "\orca-duet-mcp\"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$keeper = Join-Path $here "keep_running.py"
if (-not $Python) { $Python = Join-Path $root ".venv\Scripts\python.exe" }
# (a full path: it is held against what is registered, and the task does not run in this folder)
if (-not [System.IO.Path]::IsPathRooted($Python)) { $Python = Join-Path (Get-Location).Path $Python }
$Python = [System.IO.Path]::GetFullPath($Python)

foreach ($path in @($keeper, $Python)) {
    if ($Uninstall -and $path -eq $Python) { continue }     # a Python that is gone does not keep the task in
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Output "Not found: $path"
        Write-Output "Nothing was changed."
        exit 1
    }
}

# pythonw.exe has no window, so nothing flashes on the screen every minute.
$runner = $Python
$windowless = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
if (Test-Path -LiteralPath $windowless) { $runner = $windowless }

function Quote([string]$text) {
    # One argument of a Windows command line. A quote cannot be carried; backslashes at the end are doubled,
    # because a backslash right before the closing quote would make that quote a part of the argument.
    if ($text -match '[\x00-\x1f"]') { throw "A path or value holds a quote or a control character: nothing was changed." }
    $tail = [regex]::Match($text, '\\+$').Value
    return '"' + $text + $tail + '"'
}

# The task runs in another folder than the one this script is called from: a full path, always.
if ($Config) {
    if (-not [System.IO.Path]::IsPathRooted($Config)) { $Config = Join-Path (Get-Location).Path $Config }
    $Config = [System.IO.Path]::GetFullPath($Config)
}

# What -Install writes into the description of the task. -Uninstall asks for it.
$Described = "Starts the orca-duet MCP server when nothing listens on "

function MadeHere($task) {
    # A task this script made: its description, one action, the keeper next to this file first.
    if (-not ([string]$task.Description).StartsWith($Described)) { return $false }
    $actions = @($task.Actions)
    if ($actions.Count -ne 1) { return $false }
    return ([string]$actions[0].Arguments).StartsWith((Quote $keeper) + " ")
}

function Field($object, [string]$name) {
    # A property as text, "" when the object has none of that name (a task that was changed by hand, or by
    # another program, need not have every field).
    if ($null -eq $object) { return "" }
    $p = $object.PSObject.Properties[$name]
    if ($null -eq $p -or $null -eq $p.Value) { return "" }
    return [string]$p.Value
}

# The user -Install registers the task for: the one who runs this script. The Task Scheduler gives the name
# back without the computer or the domain in front, so the last part is what is compared.
$Me = ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name -split '\\')[-1]
$GaveWorktree = $PSBoundParameters.ContainsKey("Worktree")
$GaveStartIn = $PSBoundParameters.ContainsKey("StartIn")

function Whole($task) {
    # Everything of a task that is held against what was given, as one text: two reads of the same task
    # give the same text, and a task that changed in any of these gives another.
    $action = @($task.Actions)[0]
    return (@((Field $task "TaskName"), (Field $task "Description"), (Field $action "Execute"),
              (Field $action "Arguments"), (Field $action "WorkingDirectory"),
              (Field (Field2 $task "Principal") "UserId"), [string]@($task.Actions).Count) -join "`n")
}

function Field2($object, [string]$name) {
    # A property that is an object itself, or $null.
    if ($null -eq $object) { return $null }
    $p = $object.PSObject.Properties[$name]
    if ($null -eq $p) { return $null }
    return $p.Value
}

function Differs($task) {
    # One task of this keeper, held against the whole form -Install writes and against everything that was
    # given. Returns what does not fit (a list of sentences; empty when all fits). The arguments must be the
    # very line -Install builds: the keeper, --python, --start-in, then --config and --worktree when they
    # were given at the time, each once, and nothing else. A line that only holds the right words somewhere
    # (a second --config after the first, another option added by hand) is not that task.
    $no = @()
    $action = @($task.Actions)[0]
    $program = Field $action "Execute"
    $words = Field $action "Arguments"
    $quoted = '"[^"]*"'
    $form = '^' + [regex]::Escape((Quote $keeper)) + ' --python (' + $quoted + ') --start-in (orca|plain)' +
        '( --config (' + $quoted + '))?( --worktree (' + $quoted + '))?$'
    $m = [regex]::Match($words, $form)
    if (-not $m.Success) {
        $no += "its arguments are not the line this script registers (something was added, taken out or is there twice)"
        return ,$no
    }
    if (($program -ne $Python) -and ($program -ne $windowless)) {
        $no += "its program is $program, not the Python given here ($Python): give -Python"
    } elseif ($m.Groups[1].Value -ne (Quote $Python)) {
        $no += "it starts the server with another Python than the one given here ($Python): give -Python"
    }
    if ($Config -and ($m.Groups[4].Value -ne (Quote $Config))) {
        $no += "it was not registered with the config file $Config"
    }
    if ($GaveWorktree -and ($m.Groups[6].Value -ne $(if ($Worktree) { Quote $Worktree } else { "" }))) {
        $no += "it was not registered with that worktree"
    }
    if ($GaveStartIn -and ($m.Groups[2].Value -ne $StartIn)) {
        $no += "it was not registered with -StartIn $StartIn"
    }
    $name = Field $task "TaskName"
    if (($Port -ne 0) -and ($name -ne "keep-running-$Port")) {
        $no += "its name does not end in $Port"
    }
    if ((Field $action "WorkingDirectory") -ne $root) {
        $no += "its working folder is not the folder of this server ($root)"
    }
    $number = $name -replace '^keep-running-', ''
    $said = '^' + [regex]::Escape($Described) + '[A-Za-z0-9.:\[\]-]{1,255}:' + [regex]::Escape($number) + '\.$'
    if (-not ((Field $task "Description") -match $said)) {
        $no += "its description is not the one this script writes for a task of that name"
    }
    $who = ((Field (Field2 $task "Principal") "UserId") -split '\\')[-1]
    if ((-not $who) -or ($who -ne $Me)) {
        $no += "it does not run as the user who runs this script"
    }
    return ,$no
}

if ($Uninstall) {
    # What is registered is looked at, not the settings of the server: the config file may have changed or
    # be gone since the task was made, and the task must still be found.
    $all = @(Get-ScheduledTask -TaskPath $TaskPath -ErrorAction SilentlyContinue |
        Where-Object { $_.TaskName -match '^keep-running-[0-9]{1,5}$' })
    $made = @($all | Where-Object { MadeHere $_ })
    if ($Port -ne 0) {
        # The name is the first thing asked for; everything else must fit that very task.
        $named = @($all | Where-Object { $_.TaskName -eq "keep-running-$Port" })
        $made = @($made | Where-Object { $_.TaskName -eq "keep-running-$Port" })
        if (($made.Count -eq 0) -and ($named.Count -gt 0)) {
            Write-Output "A task with that name is there, but it does not run this keeper (another program or another script):"
            foreach ($t in $named) { Write-Output "  $TaskPath$($t.TaskName)" }
            Write-Output "It was not made by this script, so it is left alone. Nothing was changed."
            exit 1
        }
    }
    if ($made.Count -eq 0) {
        Write-Output "There is no such task. Nothing was changed."
        exit 0
    }
    $fits = @($made | Where-Object { (Differs $_).Count -eq 0 })
    if ($fits.Count -eq 0) {
        Write-Output "A task of this keeper is registered, but it is not the one asked for:"
        foreach ($t in $made) {
            Write-Output "  $TaskPath$($t.TaskName)   $([string]$t.Actions[0].Arguments)"
            foreach ($why in (Differs $t)) { Write-Output "    $why" }
        }
        Write-Output "What was given must all fit one task. Nothing was changed."
        exit 1
    }
    if ($fits.Count -gt 1) {
        Write-Output "More than one task of this keeper is registered:"
        foreach ($t in $fits) { Write-Output "  $TaskPath$($t.TaskName)   $([string]$t.Actions[0].Arguments)" }
        Write-Output "Say which one: -Uninstall -Port <the number at the end of the name>. Nothing was changed."
        exit 1
    }
    $found = $fits[0]
    $TaskName = $found.TaskName
    Write-Output "Task      : $TaskPath$TaskName"
    Write-Output "Program   : $([string]$found.Actions[0].Execute)"
    Write-Output "Arguments : $([string]$found.Actions[0].Arguments)"
    Write-Output "Runs as   : $(Field (Field2 $found "Principal") "UserId")"
    if ($DryRun) {
        Write-Output "Dry run: -Uninstall would remove the task named above. Nothing was changed."
        exit 0
    }
    # The task is read once more, by its name, right before it is removed: what is removed is what is
    # registered now, and it must still be this keeper's, fit everything that was given, and be the one shown
    # in every field that was looked at (name, description, program, arguments, working folder, user).
    $now = @(Get-ScheduledTask -TaskPath $TaskPath -TaskName $TaskName -ErrorAction SilentlyContinue)
    $same = $false
    if ($now.Count -eq 1) {
        $same = (MadeHere $now[0]) -and ((Differs $now[0]).Count -eq 0) -and
            ($now[0].TaskName -eq $TaskName) -and ((Whole $now[0]) -ceq (Whole $found))
    }
    if (-not $same) {
        Write-Output "The task changed or went away while this script looked at it. Nothing was changed."
        exit 1
    }
    Unregister-ScheduledTask -TaskPath $TaskPath -TaskName $TaskName -Confirm:$false
    Write-Output "Removed the task. The server, its settings and its key were not touched."
    exit 0
}

# Ask the keeper which address it will look at. It reads the settings of the server and starts nothing.
$ask = @($keeper, "--where")
if ($Config) { $ask += @("--config", $Config) }
if ($Port -ne 0) { $ask += @("--port", "$Port") }
$where = & $Python @ask | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-Output ($where.Trim())
    Write-Output "The port could not be settled. Nothing was changed."
    exit 1
}
$where = $where.Trim()
$watched = [int]($where -split ":")[-1]
$TaskName = "keep-running-$watched"

$words = @((Quote $keeper), "--python", (Quote $Python), "--start-in", $StartIn)
if ($Config) { $words += @("--config", (Quote $Config)) }
if ($Worktree) { $words += @("--worktree", (Quote $Worktree)) }
$arguments = $words -join " "
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

Write-Output "Task      : $TaskPath$TaskName"
Write-Output "Looks at  : $where (from the settings of the server)"
Write-Output "Runs as   : the user who runs this script (only while logged on; no administrator rights)"
Write-Output "When      : at logon, then every minute"
Write-Output "Program   : $runner"
Write-Output "Arguments : $arguments"

# These only build objects in memory. Nothing is registered by them.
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

Register-ScheduledTask -TaskPath $TaskPath -TaskName $TaskName -Action $action -Trigger @($atLogon, $everyMinute) `
    -Settings $settings -Principal $principal `
    -Description ($Described + $where + ".") | Out-Null
Write-Output "Registered. To remove it: run this script with -Uninstall (before you stop the server for good or delete its files)."
exit 0
