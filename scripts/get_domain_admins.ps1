param(
    [string]$GroupName = "Администраторы домена",

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $members = Get-ADGroupMember @srvParam -Identity $GroupName -Recursive |
        Where-Object { $_.objectClass -eq "user" }

    $usersList = @()
    foreach ($member in $members) {
        $user = Get-ADUser @srvParam -Identity $member.SamAccountName -Properties Name, SamAccountName, EmailAddress, Enabled, LastLogonDate, DistinguishedName
        $usersList += @{
            Name              = $user.Name
            SamAccountName    = $user.SamAccountName
            Email             = $user.EmailAddress
            Enabled           = $user.Enabled
            LastLogonDate     = if ($user.LastLogonDate) { $user.LastLogonDate.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
            DistinguishedName = $user.DistinguishedName
        }
    }

    $result = @{
        success = $true
        data    = @{
            GroupName = $GroupName
            Members   = $usersList
            Count     = $usersList.Count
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
