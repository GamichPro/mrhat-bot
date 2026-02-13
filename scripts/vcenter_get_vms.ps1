param(
    [Parameter(Mandatory = $true)]
    [string]$VCenterServer,

    [Parameter(Mandatory = $true)]
    [string]$VCenterUser,

    [Parameter(Mandatory = $true)]
    [string]$VCenterPassword,

    [string]$Filter = ""
)

$ErrorActionPreference = "Stop"

try {
    # Suppress certificate warnings for self-signed certs
    Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Confirm:$false -ErrorAction SilentlyContinue | Out-Null

    $secPass = ConvertTo-SecureString $VCenterPassword -AsPlainText -Force
    $cred = New-Object System.Management.Automation.PSCredential($VCenterUser, $secPass)

    $conn = Connect-VIServer -Server $VCenterServer -Credential $cred -ErrorAction Stop

    if ([string]::IsNullOrWhiteSpace($Filter)) {
        $vms = Get-VM -Server $conn | Select-Object -First 100
    }
    else {
        $vms = Get-VM -Server $conn -Name "*$Filter*" -ErrorAction SilentlyContinue | Select-Object -First 100
    }

    $vmsList = @()
    foreach ($vm in $vms) {
        $vmsList += @{
            Name         = $vm.Name
            PowerState   = $vm.PowerState.ToString()
            NumCPU       = $vm.NumCpu
            MemoryGB     = [math]::Round($vm.MemoryGB, 1)
            UsedSpaceGB  = [math]::Round($vm.UsedSpaceGB, 1)
            GuestOS      = $vm.GuestId
            VMHost       = $vm.VMHost.Name
            Notes        = $vm.Notes
        }
    }

    Disconnect-VIServer -Server $conn -Confirm:$false -ErrorAction SilentlyContinue

    $result = @{
        success = $true
        data    = @{
            VMs   = $vmsList
            Count = $vmsList.Count
        }
        error   = $null
    }
}
catch {
    try { Disconnect-VIServer -Server * -Confirm:$false -ErrorAction SilentlyContinue } catch {}

    $result = @{
        success = $false
        data    = $null
        error   = $_.Exception.Message
    }
}

$result | ConvertTo-Json -Depth 5 -Compress
