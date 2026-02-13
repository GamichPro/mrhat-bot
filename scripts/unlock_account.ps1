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

    $userBefore = Get-ADUser @srvParam -Identity $Username -Properties LockedOut
    $wasLocked = $userBefore.LockedOut

    Unlock-ADAccount @srvParam -Identity $Username

    $userAfter = Get-ADUser @srvParam -Identity $Username -Properties LockedOut

    $data = @{
        Username      = $Username
        WasLocked     = $wasLocked
        LockedOut     = $userAfter.LockedOut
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
