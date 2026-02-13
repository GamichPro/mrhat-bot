param(
    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module GroupPolicy

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $gpos = Get-GPO @srvParam -All | Select-Object DisplayName, Id, GpoStatus, CreationTime, ModificationTime, Description, Owner

    $gpoList = @()
    foreach ($gpo in $gpos) {
        $gpoList += @{
            DisplayName      = $gpo.DisplayName
            Id               = $gpo.Id.ToString()
            GpoStatus        = $gpo.GpoStatus.ToString()
            CreationTime     = $gpo.CreationTime.ToString("yyyy-MM-dd HH:mm:ss")
            ModificationTime = $gpo.ModificationTime.ToString("yyyy-MM-dd HH:mm:ss")
            Description      = $gpo.Description
            Owner            = $gpo.Owner
        }
    }

    $result = @{
        success = $true
        data    = @{
            GPOs  = $gpoList
            Count = $gpoList.Count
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
