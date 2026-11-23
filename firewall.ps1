$ErrorActionPreference = 'Stop'
$program = $env:CLAUDE_PRIVATE_BRAVE_EXE
# Windows rejects unspecified, broadcast, loopback, and IPv6 multicast range endpoints.
$remote = @('0.0.0.1-126.255.255.255', '128.0.0.0-255.255.255.254', '::2-feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')
$guards = @(
    @{
        Name = 'ClaudeCodePrivateBrowser.DenyDirectOutbound'
        DisplayName = 'Claude Code Private Brave - Block Direct Outbound'
        Protocol = 'Any'
        RemoteAddress = $remote
    },
    @{
        Name = 'ClaudeCodePrivateBrowser.DenyUdpOutbound'
        DisplayName = 'Claude Code Private Brave - Block Outbound UDP'
        Protocol = 'UDP'
        RemoteAddress = @('Any')
    }
)
if (!(Test-Path -LiteralPath $program -PathType Leaf)) {
    throw 'The dedicated Brave executable is missing.'
}

function Assert-GuardRule($rules, $guard) {
    if (@($rules).Count -ne 1) { throw "Missing or duplicate firewall rule $($guard.Name). Run install-firewall as administrator." }
    $rule = $rules[0]
    $addresses = $rule | Get-NetFirewallAddressFilter
    $application = $rule | Get-NetFirewallApplicationFilter
    $ports = $rule | Get-NetFirewallPortFilter
    $interface = $rule | Get-NetFirewallInterfaceFilter
    $interfaceType = $rule | Get-NetFirewallInterfaceTypeFilter
    $service = $rule | Get-NetFirewallServiceFilter
    if ($rule.Enabled -ne 'True' -or $rule.Profile -ne 'Any' -or
        $rule.Action -ne 'Block' -or $rule.Direction -ne 'Outbound' -or
        $application.Program -ne $program -or $addresses.LocalAddress -ne 'Any' -or
        $ports.Protocol -ne $guard.Protocol -or $ports.LocalPort -ne 'Any' -or $ports.RemotePort -ne 'Any' -or
        $interface.InterfaceAlias -ne 'Any' -or $interfaceType.InterfaceType -ne 'Any' -or $service.Service -ne 'Any' -or
        (Compare-Object ($guard.RemoteAddress | Sort-Object) ($addresses.RemoteAddress | Sort-Object))) {
        throw "Firewall rule $($guard.Name) does not match the dedicated Brave guard."
    }
}

$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
if ($profiles.Count -ne 3 -or @($profiles | Where-Object Enabled -ne 'True').Count) {
    throw 'Enable Windows Firewall for all profiles before launching the dedicated Brave browser.'
}
foreach ($guard in $guards) {
    if ($env:CLAUDE_PRIVATE_FIREWALL_MODE -eq 'install') {
        $existing = @(Get-NetFirewallRule -PolicyStore PersistentStore -Name $guard.Name -ErrorAction SilentlyContinue)
        if ($existing.Count -eq 0) {
            New-NetFirewallRule @guard -PolicyStore PersistentStore -Direction Outbound `
                -Action Block -Enabled True -Profile Any -Program $program | Out-Null
        } else {
            Assert-GuardRule $existing $guard
        }
    }
    Assert-GuardRule @(Get-NetFirewallRule -PolicyStore ActiveStore -Name $guard.Name -ErrorAction SilentlyContinue) $guard
}
Write-Output 'Firewall guard active'
