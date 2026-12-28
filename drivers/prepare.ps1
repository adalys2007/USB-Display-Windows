# Run only after independently installing the official signed driver.
# This dedicates its single device instance to USB-Display by disabling it.
#Requires -RunAsAdministrator
[CmdletBinding(SupportsShouldProcess,ConfirmImpact="High")]
param()
$ErrorActionPreference = "Stop"
$devices = @(Get-PnpDevice -Class Display -PresentOnly | Where-Object {
    $hw = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_HardwareIds).Data
    $hw -contains 'Root\MttVDD' -or $hw -contains 'MttVDD'
})
if ($devices.Count -ne 1) { throw "Expected exactly one MttVDD adapter; found $($devices.Count)." }
$d = $devices[0]
$signed = @(Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceID -eq $d.InstanceId -and $_.IsSigned })
if ($signed.Count -ne 1) { throw "Could not confirm a signed driver for $($d.InstanceId)." }
Write-Host "Dedicated adapter: $($d.InstanceId); signer: $($signed[0].Signer); version: $($signed[0].DriverVersion)"
$problem = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_ProblemCode).Data
if ($problem -eq 22) { Write-Host "Already disabled; ready."; return }
if ($PSCmdlet.ShouldProcess($d.InstanceId, "Disable dedicated virtual display adapter")) {
    Disable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false
    Write-Host "Ready: USB-Display will enable and disable this adapter per session."
}
