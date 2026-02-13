param(
    [Parameter(Mandatory = $true)]
    [string]$Filter,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

function Escape-LdapFilterString {
    param(
        [Parameter(Mandatory = $true)]
        [string]$String
    )
    $String = $String -replace '\\', '\5c'
    $String = $String -replace '\*', '\2a'
    $String = $String -replace '\(', '\28'
    $String = $String -replace '\)', '\29'
    $String = $String -replace '\x00', '\00'
    $String = $String -replace '/', '\2f'
    return $String
}

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    if ([string]::IsNullOrWhiteSpace($Filter)) {
        throw "Search filter cannot be empty"
    }

    if ($Filter.Length -gt 100) {
        throw "Search filter too long (maximum 100 characters)"
    }

    $escapedFilter = Escape-LdapFilterString $Filter

    # Search by Name, SamAccountName, GivenName, Surname, DisplayName
    $ldapFilter = "(|(Name=*$escapedFilter*)(SamAccountName=*$escapedFilter*)(GivenName=*$escapedFilter*)(Surname=*$escapedFilter*)(DisplayName=*$escapedFilter*))"

    $users = Get-ADUser @srvParam -LDAPFilter $ldapFilter -Properties `
        Name, SamAccountName, EmailAddress, Enabled, GivenName, Surname, `
        DisplayName, DistinguishedName, LastLogonDate |
        Select-Object -First 50

    $usersList = @()
    foreach ($user in $users) {
        $usersList += @{
            Name              = $user.Name
            SamAccountName    = $user.SamAccountName
            Email             = $user.EmailAddress
            Enabled           = $user.Enabled
            GivenName         = $user.GivenName
            Surname           = $user.Surname
            DisplayName       = $user.DisplayName
            LastLogonDate     = if ($user.LastLogonDate) { $user.LastLogonDate.ToString("yyyy-MM-dd HH:mm:ss") } else { $null }
            DistinguishedName = $user.DistinguishedName
        }
    }

    $data = @{
        Users = $usersList
        Count = $usersList.Count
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
