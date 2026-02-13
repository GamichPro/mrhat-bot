param(
    [string]$Filter = "",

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
        $groups = Get-ADGroup @srvParam -Filter "GroupCategory -eq 'Security'" `
            -Properties Name, Description, Member |
            Select-Object -First 100
    }
    else {
        if ($Filter.Length -gt 100) {
            throw "Search filter too long (maximum 100 characters)"
        }

        $escapedFilter = Escape-LdapFilterString $Filter

        $ldapFilter = "(&(groupCategory=1)(|(Name=*$escapedFilter*)(Description=*$escapedFilter*)))"
        $groups = Get-ADGroup @srvParam -LDAPFilter $ldapFilter `
            -Properties Name, Description, Member |
            Select-Object -First 100
    }

    $groupsList = @()
    foreach ($g in $groups) {
        $memberCount = 0
        if ($g.Member) {
            $memberCount = @($g.Member).Count
        }

        $groupsList += @{
            Name        = $g.Name
            Description = $g.Description
            MemberCount = $memberCount
        }
    }

    $data = @{
        Groups = $groupsList
        Count  = $groupsList.Count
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
