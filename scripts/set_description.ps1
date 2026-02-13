param(
    [Parameter(Mandatory = $true)]
    [string]$Identity,

    [Parameter(Mandatory = $true)]
    [string]$Description,

    [Parameter(Mandatory = $true)]
    [ValidateSet("user", "group")]
    [string]$ObjectType,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module ActiveDirectory

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    if ($ObjectType -eq "user") {
        Set-ADUser @srvParam -Identity $Identity -Description $Description
        $obj = Get-ADUser @srvParam -Identity $Identity -Properties Description
    }
    else {
        Set-ADGroup @srvParam -Identity $Identity -Description $Description
        $obj = Get-ADGroup @srvParam -Identity $Identity -Properties Description
    }

    $data = @{
        Identity    = $Identity
        ObjectType  = $ObjectType
        Description = $obj.Description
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
