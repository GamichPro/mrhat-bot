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
    [ValidateSet("start", "stop", "restart", "shutdown")]
    [string]$Action
)

$ErrorActionPreference = "Stop"

try {
    Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Confirm:$false -ErrorAction SilentlyContinue | Out-Null

    $secPass = ConvertTo-SecureString $VCenterPassword -AsPlainText -Force
    $cred = New-Object System.Management.Automation.PSCredential($VCenterUser, $secPass)

    $conn = Connect-VIServer -Server $VCenterServer -Credential $cred -ErrorAction Stop

    $vm = Get-VM -Server $conn -Name $VMName -ErrorAction Stop

    switch ($Action) {
        "start" {
            if ($vm.PowerState -eq "PoweredOn") {
                throw "VM '$VMName' is already powered on"
            }
            Start-VM -VM $vm -Confirm:$false -ErrorAction Stop | Out-Null
            $message = "VM '$VMName' is starting"
        }
        "stop" {
            if ($vm.PowerState -eq "PoweredOff") {
                throw "VM '$VMName' is already powered off"
            }
            Stop-VM -VM $vm -Confirm:$false -ErrorAction Stop | Out-Null
            $message = "VM '$VMName' force stop sent"
        }
        "restart" {
            if ($vm.PowerState -eq "PoweredOff") {
                throw "VM '$VMName' is powered off, cannot restart"
            }
            Restart-VM -VM $vm -Confirm:$false -ErrorAction Stop | Out-Null
            $message = "VM '$VMName' restart sent"
        }
        "shutdown" {
            if ($vm.PowerState -eq "PoweredOff") {
                throw "VM '$VMName' is already powered off"
            }
            Shutdown-VMGuest -VM $vm -Confirm:$false -ErrorAction Stop | Out-Null
            $message = "VM '$VMName' graceful shutdown sent"
        }
    }

    # Get updated state
    $vm = Get-VM -Server $conn -Name $VMName
    $newState = $vm.PowerState.ToString()

    Disconnect-VIServer -Server $conn -Confirm:$false -ErrorAction SilentlyContinue

    $result = @{
        success = $true
        data    = @{
            VMName   = $VMName
            Action   = $Action
            Message  = $message
            NewState = $newState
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
