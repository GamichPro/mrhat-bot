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

    Disable-ADAccount @srvParam -Identity $Username

    $user = Get-ADUser @srvParam -Identity $Username -Properties Enabled

    $data = @{
        Username = $Username
        Enabled  = $user.Enabled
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
