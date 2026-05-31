param(
    [string]$TaskName = "BotPrecios",
    [string]$PythonPath = "python",
    [string]$ScriptPath = "C:\Users\andre\Documents\PROYECTOS\BOT SCRAPING\bot_precios.py",
    [string]$StartTime = "10:00"
)

if (-not $env:TELEGRAM_TOKEN -or -not $env:CHAT_ID) {
    Write-Error "Debes definir TELEGRAM_TOKEN y CHAT_ID antes de ejecutar este script"
    exit 1
}

$action = New-ScheduledTaskAction -Execute $PythonPath -Argument "`"$ScriptPath`""
$trigger = New-ScheduledTaskTrigger -Daily -At $StartTime

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$task = New-ScheduledTask -Action $action -Trigger $trigger -Principal $principal -Settings $settings

Register-ScheduledTask -TaskName $TaskName -InputObject $task -Force | Out-Null

Write-Host "Tarea '$TaskName' creada/actualizada para ejecutarse diariamente a las $StartTime"
Write-Host "Importante: la tarea necesitara TELEGRAM_TOKEN y CHAT_ID disponibles en el entorno del usuario."
