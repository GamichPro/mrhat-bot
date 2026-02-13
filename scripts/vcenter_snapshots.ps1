param(
    [Parameter(Mandatory = $true)]
    [string]$VCenterServer,

    [Parameter(Mandatory = $true)]
    [string]$VCenterUser,

    [Parameter(Mandatory = $true)]
    [string]$VCenterPassword,

    [Parameter(Mandatory = $true)]
    [string]$VMName,

    [Parameter(Mandatory = $true)]
    [ValidateSet("list", "create", "remove", "revert")]
    [string]$Action,

    [string]$SnapshotName = ""
)

$ErrorActionPreference = "Stop"

try {
    Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Confirm:$false -ErrorAction SilentlyContinue | Out-Null

    $secPass = ConvertTo-SecureString $VCenterPassword -AsPlainText -Force
    $cred = New-Object System.Management.Automation.PSCredential($VCenterUser, $secPass)

    $conn = Connect-VIServer -Server $VCenterServer -Credential $cred -ErrorAction Stop

    $vm = Get-VM -Server $conn -Name $VMName -ErrorAction Stop

    switch ($Action) {
        "list" {
            $snapshots = Get-Snapshot -VM $vm -ErrorAction Stop

            $snapList = @()
            foreach ($snap in $snapshots) {
                $snapList += @{
                    Name        = $snap.Name
                    Description = $snap.Description
                    Created     = $snap.Created.ToString("yyyy-MM-dd HH:mm:ss")
                    SizeGB      = [math]::Round($snap.SizeGB, 2)
                    IsCurrent   = $snap.IsCurrent
                    PowerState  = $snap.PowerState.ToString()
                }
            }

            $data = @{
                VMName    = $VMName
                Snapshots = $snapList
                Count     = $snapList.Count
            }
        }
        "create" {
            if ([string]::IsNullOrWhiteSpace($SnapshotName)) {
                $SnapshotName = "snap_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
            }
            $snap = New-Snapshot -VM $vm -Name $SnapshotName -Description "Created by AD Bot" -Confirm:$false -ErrorAction Stop

            $data = @{
                VMName       = $VMName
                SnapshotName = $snap.Name
                Message      = "Snapshot '$($snap.Name)' created"
                Created      = $snap.Created.ToString("yyyy-MM-dd HH:mm:ss")
            }
        }
        "remove" {
            if ([string]::IsNullOrWhiteSpace($SnapshotName)) {
                throw "SnapshotName is required for remove action"
            }
            $snap = Get-Snapshot -VM $vm -Name $SnapshotName -ErrorAction Stop
            Remove-Snapshot -Snapshot $snap -Confirm:$false -ErrorAction Stop

            $data = @{
                VMName       = $VMName
                SnapshotName = $SnapshotName
                Message      = "Snapshot '$SnapshotName' removed"
            }
        }
        "revert" {
            if ([string]::IsNullOrWhiteSpace($SnapshotName)) {
                throw "SnapshotName is required for revert action"
            }
            $snap = Get-Snapshot -VM $vm -Name $SnapshotName -ErrorAction Stop
            Set-VM -VM $vm -Snapshot $snap -Confirm:$false -ErrorAction Stop | Out-Null

            $data = @{
                VMName       = $VMName
                SnapshotName = $SnapshotName
                Message      = "Reverted to snapshot '$SnapshotName'"
            }
        }
    }

    Disconnect-VIServer -Server $conn -Confirm:$false -ErrorAction SilentlyContinue

    $result = @{
        success = $true
        data    = $data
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
