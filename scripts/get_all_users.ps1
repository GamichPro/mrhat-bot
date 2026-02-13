param(
    [int]$Limit = 100,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $users = Get-ADUser @srvParam -Filter * -Properties Name, SamAccountName, EmailAddress, Enabled, DistinguishedName |
        Select-Object -First $Limit

    $usersList = @()
    foreach ($user in $users) {
        $usersList += @{
            Name              = $user.Name
            SamAccountName    = $user.SamAccountName
            Email             = $user.EmailAddress
            Enabled           = $user.Enabled
            DistinguishedName = $user.DistinguishedName
        }
    }

    $result = @{
        success = $true
        data    = @{
            Users = $usersList
            Count = $usersList.Count
        }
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
