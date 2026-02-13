param(
    [Parameter(Mandatory = $true)]
    [string]$Username,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $user = Get-ADUser @srvParam -Identity $Username -Properties `
        Name, SamAccountName, EmailAddress, Enabled, LockedOut, `
        LastLogonDate, MemberOf, DistinguishedName

    $memberOf = @()
    if ($user.MemberOf) {
        $memberOf = $user.MemberOf | ForEach-Object {
            ($_ -split ',')[0] -replace '^CN=', ''
        }
    }

    $data = @{
        Name              = $user.Name
        SamAccountName    = $user.SamAccountName
        Email             = $user.EmailAddress
        Enabled           = $user.Enabled
        LockedOut         = $user.LockedOut
        LastLogonDate     = if ($user.LastLogonDate) { $user.LastLogonDate.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
        MemberOf          = $memberOf
        DistinguishedName = $user.DistinguishedName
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
