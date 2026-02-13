#Requires -RunAsAdministrator
Write-Host "Legacy installer disabled. Use NSSM or your own service wrapper instead." -ForegroundColor Yellow
Write-Host "Example: nssm install MrHatBot python.exe -m bot.main" -ForegroundColor Cyan
exit 1
