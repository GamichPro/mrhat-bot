param(
    [Parameter(Mandatory = $true)]
    [string]$GroupName,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $group = Get-ADGroup @srvParam -Identity $GroupName -Properties Description

    $members = Get-ADGroupMember @srvParam -Identity $GroupName -Recursive |
        Where-Object { $_.objectClass -eq "user" } |
        ForEach-Object {
            Get-ADUser @srvParam -Identity $_.SamAccountName -Properties Name, SamAccountName, EmailAddress, Enabled
        }

    $membersList = @()
    foreach ($member in $members) {
        $membersList += @{
            Name           = $member.Name
            SamAccountName = $member.SamAccountName
            Email          = $member.EmailAddress
            Enabled        = $member.Enabled
        }
    }

    $data = @{
        GroupName   = $group.Name
        Description = $group.Description
        Members     = $membersList
        Count       = $membersList.Count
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
