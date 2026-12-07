# Registra tareas programadas de Windows para el usuario actual (ejecutar en PowerShell como ese usuario).
#  - TradingAIPro-Inicio : al iniciar sesión, arranca gateway + dashboard (MT5 debe abrirse también al iniciar sesión).
#  - TradingAIPro-Backup : copia de seguridad diaria 03:17.
#  - TradingAIPro-Salud  : chequeo cada 5 minutos con aviso por Telegram.
# Requisito en VPS: inicio de sesión automático del usuario (netplwiz) para que MT5 y los servicios corran tras un reinicio.
$root = Split-Path -Parent $PSScriptRoot
$user = "$env:USERDOMAIN\$env:USERNAME"
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$p = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive

$a = New-ScheduledTaskAction -Execute "$root\scripts\iniciar_produccion.bat" -WorkingDirectory $root
$t = New-ScheduledTaskTrigger -AtLogOn -User $user
$t.Delay = "PT60S"   # dar tiempo a que MT5 se conecte
Register-ScheduledTask -TaskName "TradingAIPro-Inicio" -Action $a -Trigger $t -Settings $set -Principal $p -Force

$a = New-ScheduledTaskAction -Execute "$root\scripts\backup.bat" -WorkingDirectory $root
$t = New-ScheduledTaskTrigger -Daily -At 3:17am
Register-ScheduledTask -TaskName "TradingAIPro-Backup" -Action $a -Trigger $t -Settings $set -Principal $p -Force

$a = New-ScheduledTaskAction -Execute "$root\scripts\salud.bat" -WorkingDirectory $root
$t = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName "TradingAIPro-Salud" -Action $a -Trigger $t -Settings $set -Principal $p -Force

Write-Host "Tareas registradas. Revise: Programador de tareas > Biblioteca."
