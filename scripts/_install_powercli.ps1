$env:PSModulePath = "C:\Program Files\WindowsPowerShell\Modules;C:\Windows\system32\WindowsPowerShell\v1.0\Modules;$($env:USERPROFILE)\Documents\WindowsPowerShell\Modules"
Import-Module PackageManagement -ErrorAction Stop
Import-Module PowerShellGet -ErrorAction Stop
Install-Module -Name VMware.PowerCLI -Scope CurrentUser -Force -AllowClobber -SkipPublisherCheck
Write-Host "VMware.PowerCLI installed successfully"
