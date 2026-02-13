param(
    [Parameter(Mandatory = $true)]
    [string]$GPOName,

    [string]$Server = ""
)

$ErrorActionPreference = "Stop"

try {
    Import-Module GroupPolicy

    $srvParam = @{}
    if ($Server) { $srvParam['Server'] = $Server }

    $gpo = Get-GPO @srvParam -Name $GPOName

    # Get GPO report as XML for parsing key settings
    $reportXml = Get-GPOReport @srvParam -Guid $gpo.Id -ReportType Xml

    # Get linked OUs
    [xml]$xml = $reportXml
    $links = @()
    $linksNodes = $xml.GPO.LinksTo
    if ($linksNodes) {
        foreach ($link in $linksNodes.Link) {
            $links += @{
                SOMName = $link.SOMName
                SOMPath = $link.SOMPath
                Enabled = $link.Enabled
            }
        }
    }

    $result = @{
        success = $true
        data    = @{
            DisplayName      = $gpo.DisplayName
            Id               = $gpo.Id.ToString()
            GpoStatus        = $gpo.GpoStatus.ToString()
            CreationTime     = $gpo.CreationTime.ToString("yyyy-MM-dd HH:mm:ss")
            ModificationTime = $gpo.ModificationTime.ToString("yyyy-MM-dd HH:mm:ss")
            Description      = $gpo.Description
            Owner            = $gpo.Owner
            DomainName       = $gpo.DomainName
            Links            = $links
            LinksCount       = $links.Count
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
