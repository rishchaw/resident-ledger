[CmdletBinding()]
param(
    [datetime] $At = [datetime]::Today.AddHours(8),
    [switch] $Replace
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
$runner = Join-Path $project 'scripts\send_rent_reminders.py'
$settings = Join-Path $project '.env.rent-reminders'
foreach ($file in @($python, $runner, $settings)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw 'Set up the project virtual environment and .env.rent-reminders first.'
    }
}
$values = @{}
foreach ($line in Get-Content -LiteralPath $settings) {
    if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*?)\s*$') {
        $values[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
    }
}
foreach ($key in @('RENT_REMINDER_URL', 'ADMIN_TOKEN', 'RENT_SMTP_HOST', 'RENT_EMAIL_FROM', 'RENT_EMAIL_TO')) {
    if ([string]::IsNullOrWhiteSpace($values[$key])) {
        throw "Fill in $key in .env.rent-reminders before scheduling."
    }
}
$taskName = 'TicketPilot Rent Reminders'
if ((Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) -and -not $Replace) {
    throw 'This task already exists. Use -Replace to change the schedule.'
}
$logDirectory = Join-Path $project '.tools'
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$logFile = Join-Path $logDirectory 'rent-reminders-status.log'
$arguments = '"{0}" --env-file "{1}" --send --log-file "{2}"' -f $runner, $settings, $logFile
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$preferences = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $preferences -Principal $principal -Force:$Replace | Out-Null
Write-Output "TicketPilot rent reminders will run daily at $($At.ToString('HH:mm')) PC local time while your Windows account is signed in."
