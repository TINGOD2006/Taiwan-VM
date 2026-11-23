$ErrorActionPreference = 'Stop'
$ruleName = 'ClaudeCodePrivateBrowser.DenyDirectOutbound'
$program = $env:CLAUDE_PRIVATE_BRAVE_EXE
# Windows rejects unspecified, broadcast, loopback, and IPv6 multicast range endpoints.
$remote = @('0.0.0.1-126.255.255.255', '128.0.0.0-255.255.255.254', '::2-feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')
if (!(Test-Path -LiteralPath $program -PathType Leaf)) {
    throw 'The dedicated Brave executable is missing.'
}

function Assert-GuardRule($rules) {
    if (@($rules).Count -ne 1) { throw 'The dedicated Brave firewall rule is missing or duplicated.' }
    $rule = $rules[0]
    $addresses = $rule | Get-NetFirewallAddressFilter
    $application = $rule | Get-NetFirewallApplicationFilter
    $ports = $rule | Get-NetFirewallPortFilter
    if ($rule.Enabled -ne 'True' -or $rule.Profile -ne 'Any' -or
        $rule.Action -ne 'Block' -or $rule.Direction -ne 'Outbound' -or
        $application.Program -ne $program -or $addresses.LocalAddress -ne 'Any' -or
        $ports.Protocol -ne 'Any' -or $ports.LocalPort -ne 'Any' -or $ports.RemotePort -ne 'Any' -or
        (Compare-Object ($remote | Sort-Object) ($addresses.RemoteAddress | Sort-Object))) {
        throw 'The existing firewall rule does not match the dedicated Brave guard.'
    }
}

if ($env:CLAUDE_PRIVATE_FIREWALL_MODE -eq 'install') {
    $existing = @(Get-NetFirewallRule -PolicyStore PersistentStore -Name $ruleName -ErrorAction SilentlyContinue)
    if ($existing.Count -eq 0) {
        New-NetFirewallRule -PolicyStore PersistentStore -Name $ruleName `
            -DisplayName 'Claude Code Private Brave - Block Direct Outbound' `
            -Description 'Dedicated Brave may reach the IPv4 loopback proxy. External IPv4 and IPv6 unicast are blocked.' `
            -Direction Outbound -Action Block -Enabled True -Profile Any `
            -Program $program -RemoteAddress $remote | Out-Null
    } else {
        Assert-GuardRule $existing
    }
}

$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
if ($profiles.Count -ne 3 -or @($profiles | Where-Object Enabled -ne 'True').Count) {
    throw 'Enable Windows Firewall for all profiles before launching the dedicated Brave browser.'
}
Assert-GuardRule @(Get-NetFirewallRule -PolicyStore ActiveStore -Name $ruleName -ErrorAction SilentlyContinue)
Write-Output 'Firewall guard active'
