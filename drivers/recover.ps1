# Crash recovery for a dedicated MttVDD instance. Close USB-Display first.
#Requires -RunAsAdministrator
[CmdletBinding(SupportsShouldProcess,ConfirmImpact="High")]
param()
$ErrorActionPreference = "Stop"
$reg = Get-ItemProperty -Path 'HKLM:\SOFTWARE\MikeTheTech\VirtualDisplayDriver' -Name VDDPATH -ErrorAction SilentlyContinue
$root = if ($reg.VDDPATH) { $reg.VDDPATH } else { 'C:\VirtualDisplayDriver' }
$backup = Join-Path $root 'vdd_settings.usb-display-backup.json'
$xml = Join-Path $root 'vdd_settings.xml'
if (-not (Test-Path -LiteralPath $backup)) { throw "No USB-Display recovery journal found." }
$data = Get-Content -LiteralPath $backup -Raw | ConvertFrom-Json
$hw = (Get-PnpDeviceProperty -InstanceId $data.instance -KeyName DEVPKEY_Device_HardwareIds).Data
if (-not ($hw -contains 'Root\MttVDD' -or $hw -contains 'MttVDD')) { throw "Journal does not identify an MttVDD device." }
if ($PSCmdlet.ShouldProcess($data.instance,"Disable dedicated adapter and restore backed-up XML")) {
    $problem = (Get-PnpDeviceProperty -InstanceId $data.instance -KeyName DEVPKEY_Device_ProblemCode).Data
    if ($problem -ne 22) { Disable-PnpDevice -InstanceId $data.instance -Confirm:$false }
    if ($null -eq $data.original) { Remove-Item -LiteralPath $xml -ErrorAction SilentlyContinue }
    else { [IO.File]::WriteAllBytes($xml,[Convert]::FromBase64String($data.original)) }
    Remove-Item -LiteralPath $backup
    Write-Host "Virtual adapter disabled and original XML restored. Review Windows Display settings."
}
