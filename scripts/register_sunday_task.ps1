# Registers a Windows Scheduled Task to run Sunday morning deal discovery & inbox watch.
param(
    [string]$ProjectDir = "C:\Users\Eric\ai-slop-delivery",
    [string]$TaskName = "AISlopDelivery_Sunday"
)

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -Command `"cd '$ProjectDir'; python -m ai_slop_delivery.cli watch; python -m ai_slop_delivery.cli discover`""

$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 9:00AM
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "AI Slop Delivery weekly Sunday discovery & inbox watchdog" `
    -Force

Write-Host "Registered scheduled task '$TaskName' for Sundays at 9:00 AM."
