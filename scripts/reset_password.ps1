param(
    [Parameter(Mandatory = $true)]
    [string]$Username,

    [Parameter(Mandatory = $true)]
    [string]$NewPassword,

    [Parameter(Mandatory = $false)]
    [bool]$MustChangePassword = $true,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $securePassword = ConvertTo-SecureString $NewPassword -AsPlainText -Force

    Set-ADAccountPassword @srvParam -Identity $Username -NewPassword $securePassword -Reset

    if ($MustChangePassword) {
        Set-ADUser @srvParam -Identity $Username -ChangePasswordAtLogon $true
    }

    $data = @{
        Username           = $Username
        MustChangePassword = $MustChangePassword
        PasswordReset      = $true
    }

    $result = @{
        success = $true
        data    = $data
        error   = $null
    }
}
catch {
    $result = @{
        success = $false
        data    = $null
        error   = $_.Exception.Message
    }
}

$result | ConvertTo-Json -Depth 5 -Compress
