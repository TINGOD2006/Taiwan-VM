param([switch]$Restore, [switch]$Recover, [switch]$EnableAuto, [switch]$AutoCheck, [string]$VpsAddress)
$ErrorActionPreference = 'Stop'
$guard = Join-Path $env:ProgramFiles 'TaiwanVpsGuard'
$stateFile = Join-Path $guard 'state.json'
$recovery = Join-Path $guard 'Restore.ps1'
$group = 'TaiwanVpsGuard'
$watchdog = 'TaiwanVpsGuard-Rollback'
$normalStart = 'TaiwanVpsGuard-RestoreClient'
$monitor = 'TaiwanVpsGuard-AutoCheck'
$healthFile = Join-Path $guard 'health.json'
$routeFile = Join-Path $guard 'managed-route.json'
$script:diagnosis = 'checking'
$script:probeMs = $null
$script:probeName = $null
$script:uplink = $null
$script:vmMs = $null
$script:vmTimeouts = 0
$sysPs = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$admin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (!$admin.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator permission is required.' }
function Log($message) { Add-Content -LiteralPath (Join-Path $guard 'status.log') -Value ("{0:s} {1}" -f (Get-Date),$message) }
function Set-GuardHealth([string]$status, [int]$failures = 0) {
    $now = [DateTimeOffset]::UtcNow
    $delay = if ($failures) { [math]::Min(300, 60 * [math]::Pow(2, [math]::Min(3,$failures-1))) } else { 0 }
    $value = @{status=$status; checked=$now.ToUnixTimeSeconds(); failures=$failures; retryAfter=$now.AddSeconds($delay).ToUnixTimeSeconds()}
    $value.reason = $script:diagnosis
    $value.probe = $script:probeName
    $value.httpsMs = $script:probeMs
    $value.uplink = $script:uplink
    $value.vmMs = $script:vmMs
    $value.vmTimeouts = $script:vmTimeouts
    $value.lastIssue = $null
    if (Test-Path -LiteralPath $healthFile) {
        try { $value.lastIssue = (Get-Content -Raw -LiteralPath $healthFile | ConvertFrom-Json).lastIssue } catch {}
    }
    if ($script:diagnosis -notin 'checking','ok') {
        $value.lastIssue = @{reason=$script:diagnosis; at=$value.checked}
    }
    $tmp = Join-Path $guard ('health-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tmp,($value | ConvertTo-Json -Compress))
        if (Test-Path -LiteralPath $healthFile) {
            [IO.File]::Replace($tmp,$healthFile,"$tmp.bak")
            [IO.File]::Delete("$tmp.bak")
        }
        else { [IO.File]::Move($tmp,$healthFile) }
    } finally { if (Test-Path -LiteralPath $tmp) { [IO.File]::Delete($tmp) } }
    # Only timing and diagnostic codes. Bound the history even on an always-on PC.
    try {
        $history = Join-Path $guard 'link-health.jsonl'
        if ((Test-Path -LiteralPath $history) -and (Get-Item -LiteralPath $history).Length -ge 2MB) {
            Move-Item -LiteralPath $history -Destination "$history.previous" -Force
        }
        $value | ConvertTo-Json -Compress | Add-Content -LiteralPath $history -Encoding UTF8
    } catch { Write-Verbose 'Link history unavailable.' }
}
function Register-GuardMonitor {
    $who=[Security.Principal.WindowsIdentity]::GetCurrent().Name
    $arguments='-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -AutoCheck' -f $recovery
    $action=New-ScheduledTaskAction -Execute $sysPs -Argument $arguments -WorkingDirectory $guard
    $timer=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $login=New-ScheduledTaskTrigger -AtLogOn -User $who
    $principal=New-ScheduledTaskPrincipal -UserId $who -RunLevel Highest -LogonType Interactive
    $options=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
    $null=Register-ScheduledTask -TaskName $monitor -Action $action -Trigger @($timer,$login) -Principal $principal -Settings $options -Force
}
function Install-GuardMonitor([string]$clientRoot) {
    # The scheduled action runs only from the administrator-owned installation.
    $hash=(Get-FileHash -LiteralPath (Join-Path $clientRoot 'v2rayN.exe') -Algorithm SHA256).Hash
    if ($PSCommandPath -ne $recovery) {
        Copy-Item -LiteralPath $PSCommandPath -Destination $recovery -Force
    }
    $hash | Set-Content -LiteralPath (Join-Path $guard 'client.sha256') -Encoding ASCII
    Set-GuardHealth 'starting'
    Register-GuardMonitor
}
function Set-Tun($root, [bool]$enabled, $previousOptions = $null) {
    $path = Join-Path $root 'guiConfigs\guiNConfig.json'
    $json = [IO.File]::ReadAllText($path) | ConvertFrom-Json
    $json.TunModeItem.EnableTun = $enabled
    if ($enabled) {
        $json.TunModeItem.AutoRoute = $true
        $json.TunModeItem.StrictRoute = $true
        $json.TunModeItem.Stack = 'gvisor'
        $json.TunModeItem.Mtu = 1280
        $json.TunModeItem.EnableIPv6Address = $false
        $json.TunModeItem.EnableLegacyProtect = $true
    } elseif ($previousOptions) {
        foreach ($key in @('AutoRoute','StrictRoute','Stack','Mtu','EnableIPv6Address','EnableLegacyProtect')) {
            $json.TunModeItem.$key = $previousOptions.$key
        }
    }
    $tmp = "$path.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($tmp,($json | ConvertTo-Json -Depth 99),[Text.UTF8Encoding]::new($false))
    $backup = "$tmp.bak"
    [IO.File]::Replace($tmp,$path,$backup)
    [IO.File]::Delete($backup)
}
function Stop-Client($root) {
    foreach ($name in @('v2rayN','xray','sing-box')) {
        foreach($p in @(Get-Process -Name $name -ErrorAction SilentlyContinue)){
            if ($p.Path -and $p.Path.StartsWith(($root+'\'),[StringComparison]::OrdinalIgnoreCase)){
                Stop-Process -Id $p.Id -Force
                $null=$p.WaitForExit(8000)
            }
        }
    }
}
function Remove-ManagedRoute {
    if (!(Test-Path -LiteralPath $routeFile)) {return}
    $owned=Get-Content -Raw -LiteralPath $routeFile | ConvertFrom-Json
    Assert-IPv4 $owned.endpoint
    Assert-IPv4 $owned.gateway
    $route=@{DestinationPrefix=($owned.endpoint+'/32');InterfaceIndex=$owned.index;NextHop=$owned.gateway}
    $persistent=Get-NetRoute @route -PolicyStore PersistentStore -ErrorAction SilentlyContinue
    if (!$persistent) {
        Get-NetRoute @route -PolicyStore ActiveStore -ErrorAction SilentlyContinue |
            Where-Object RouteMetric -eq 1 | Remove-NetRoute -Confirm:$false
    }
    Remove-Item -LiteralPath $routeFile
}
function Sync-ManagedRoute([string]$endpoint) {
    # Scope the bypass to the VM. Re-evaluate the gateway after logon or roaming.
    $prefix=$endpoint+'/32'
    $adapters=@(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')
    $wired=@($adapters | Where-Object InterfaceType -eq 6 | Select-Object -ExpandProperty ifIndex)
    $routes=@(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -PolicyStore ActiveStore -ErrorAction SilentlyContinue |
        Where-Object { $_.InterfaceIndex -in $adapters.ifIndex -and $_.NextHop -ne '0.0.0.0' } |
        Sort-Object @{Expression={if ($_.InterfaceIndex -in $wired) {0} else {1}}},
                    @{Expression={[int]$_.RouteMetric + [int]$_.InterfaceMetric}})
    if (!$routes.Count) {
        $script:diagnosis='offline'
        throw 'No active physical IPv4 gateway.'
    }
    $best=$routes[0]
    $script:uplink=if ($best.InterfaceIndex -in $wired) {'ethernet'} else {'wireless-or-other'}
    if (Test-Path -LiteralPath $routeFile) {
        $owned=Get-Content -Raw -LiteralPath $routeFile | ConvertFrom-Json
        if ($owned.index -ne $best.InterfaceIndex -or $owned.gateway -ne $best.NextHop -or $owned.endpoint -ne $endpoint) {
            Remove-ManagedRoute
        }
    }
    $current=@(Get-NetRoute -DestinationPrefix $prefix -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
    if ($current.Count) {
        if ($current.Count -ne 1 -or $current[0].InterfaceIndex -ne $best.InterfaceIndex -or $current[0].NextHop -ne $best.NextHop) {
            $script:uplink='custom'
        }
        return
    }
    $record=@{endpoint=$endpoint;index=$best.InterfaceIndex;gateway=$best.NextHop}
    $null=New-NetRoute -DestinationPrefix $prefix -InterfaceIndex $best.InterfaceIndex -NextHop $best.NextHop -RouteMetric 1 -PolicyStore ActiveStore
    try {
        $record | ConvertTo-Json -Compress | Set-Content -LiteralPath $routeFile -Encoding ASCII
    } catch {
        Remove-NetRoute -DestinationPrefix $prefix -InterfaceIndex $best.InterfaceIndex -NextHop $best.NextHop -PolicyStore ActiveStore -Confirm:$false
        throw
    }
}
function Restore-Network {
    $saved=Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    if(Get-ScheduledTask -TaskName $monitor -ErrorAction SilentlyContinue){
        Unregister-ScheduledTask -TaskName $monitor -Confirm:$false
    }
    Stop-Client $saved.root
    Set-Tun $saved.root ([bool]$saved.tun) $saved.previousOptions
    Remove-ManagedRoute
    Get-NetFirewallRule -PolicyStore PersistentStore -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Start-ScheduledTask -TaskName $normalStart
    Start-Sleep -Seconds 2
    Unregister-ScheduledTask -TaskName $watchdog -Confirm:$false -ErrorAction SilentlyContinue
    Log 'Restored original TUN setting and removed only TaiwanVpsGuard rules.'
    Remove-Item -LiteralPath $stateFile
    Remove-Item -LiteralPath $healthFile,(Join-Path $guard 'client.sha256') -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $normalStart -Confirm:$false -ErrorAction SilentlyContinue
}
if (@(@($Restore,$Recover,$EnableAuto,$AutoCheck) | Where-Object {$_}).Count -gt 1) {throw 'Choose one TUN operation.'}
function Assert-IPv4([string]$address) {
    $parsedAddress = $null
    if ($address -notmatch '^(\d{1,3}\.){3}\d{1,3}$' -or ![Net.IPAddress]::TryParse($address, [ref]$parsedAddress) -or $parsedAddress.ToString() -ne $address) {
        throw 'A verified VPS IPv4 is required.'
    }
}
$vps = $VpsAddress
if ((Test-Path -LiteralPath $guard) -and
    ((Get-Item -LiteralPath $guard).Attributes -band [IO.FileAttributes]::ReparsePoint)) {throw 'Unexpected guard path'}
function Test-ExitSite([string]$site, [string]$socks='') {
    $uri=[uri]$site
    $script:probeName=$uri.Host
    $options=if ($socks) { @('--proxy',$socks,'--noproxy','localhost') } else { @('--noproxy','*') }
    $timer=[Diagnostics.Stopwatch]::StartNew()
    $response=@(& "$env:SystemRoot\System32\curl.exe" --disable @options -4 -fs --connect-timeout 4 --max-time 7 $site)
    $code=$LASTEXITCODE
    $script:probeMs=$timer.ElapsedMilliseconds
    if ($code -ne 0) {return $false}
    if ($uri.Host -eq 'checkip.amazonaws.com') {
        $reported=($response -join '').Trim()
    } else {
        $reported=($response | Where-Object {$_ -match '^ip='} | Select-Object -First 1) -replace '^ip=',''
        if ($reported -and $response -notcontains 'loc=TW') {
            $script:diagnosis='exit-mismatch'
            throw 'Country check failed. Guard remains active.'
        }
    }
    if (!$reported) {return $false}
    if ($reported -ne $vps) {
        $script:diagnosis='exit-mismatch'
        throw 'Unexpected egress. Guard remains active.'
    }
    return $true
}
function Test-RelayPort([string]$endpoint) {
    foreach ($attempt in 1..2) {
        $tcp=[Net.Sockets.TcpClient]::new()
        try {
            $watch=[Diagnostics.Stopwatch]::StartNew()
            $connect=$tcp.ConnectAsync([Net.IPAddress]::Parse($endpoint),443)
            if ($connect.Wait(2200) -and $tcp.Connected) {
                $script:vmMs=$watch.ElapsedMilliseconds
                return $true
            }
        } catch { Write-Verbose 'Relay TCP probe failed.' }
        finally { $tcp.Dispose() }
        $script:vmTimeouts++
    }
    return $false
}
function Get-LinkFailure([string]$clientRoot, [bool]$hasTunnel) {
    if (!(Test-RelayPort $vps)) {return 'vm-path'}
    if (!$hasTunnel) {return 'tun-down'}
    $profile=Get-Content -LiteralPath (Join-Path $clientRoot 'binConfigs\config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $port=($profile.inbounds | Where-Object tag -eq 'socks' | Select-Object -First 1).port
    if (!$port -or !(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) {
        return 'core-down'
    }
    if (Test-ExitSite 'https://1.1.1.1/cdn-cgi/trace') {return 'dns-suspected'}
    $proxy="socks5h://127.0.0.1:$port"
    if ((Test-ExitSite 'https://www.cloudflare.com/cdn-cgi/trace' $proxy) -or
        (Test-ExitSite 'https://checkip.amazonaws.com/' $proxy)) {return 'tun-path'}
    return 'relay-or-upstream'
}
function Wait-TaiwanEgress([string]$url,[string]$phase,[switch]$CheckExisting) {
    # An installed TUN route can precede a working Windows DNS resolver.
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    $attempt = 0
    do {
        $attempt++
        $probeUrl=$url
        if ($CheckExisting -or $phase -eq 'Recovered DNS/HTTPS') {
            $sites=@($url,'https://checkip.amazonaws.com/','https://speed.cloudflare.com/cdn-cgi/trace')
            $probeUrl=$sites[($attempt-1) % $sites.Count]
        }
        if (Test-ExitSite $probeUrl) {
            $script:diagnosis=if ($attempt -gt 1) {'retry-ok'} else {'ok'}
            if (!$AutoCheck -or $attempt -gt 1) { Log "$phase passed on attempt $attempt." }
            if ($CheckExisting) { return $true }
            return
        }
        Log "$phase failed at $script:probeName (attempt $attempt)."
        if ($CheckExisting -and $attempt -ge 3) { return $false }
        Start-Sleep -Seconds 2
    } while ($deadline.Elapsed.TotalSeconds -lt 42)
    throw "$phase timed out waiting for a verified Taiwan exit."
}
function Test-Blocked([string]$url,[string]$family='-4'){
    # Windows PowerShell maps native stderr into an ErrorRecord.
    $ErrorActionPreference='Continue'
    & "$env:SystemRoot\System32\curl.exe" --disable --noproxy '*' $family -ksS --connect-timeout 3 --max-time 4 -o NUL $url 2>$null
    return ($LASTEXITCODE -ne 0)
}
function Test-DnsAnswer {
    # A direct UDP query for example.com A, independent of the Windows DNS cache.
    $packet=[byte[]](0x47,0x51,1,0,0,1,0,0,0,0,0,0,7,101,120,97,109,112,108,101,3,99,111,109,0,0,1,0,1)
    $udp=New-Object Net.Sockets.UdpClient
    try {
        $udp.Client.ReceiveTimeout=2800
        $udp.Connect('1.1.1.1',53)
        $null=$udp.Send($packet,$packet.Length)
        $peer=[Net.IPEndPoint]::new([Net.IPAddress]::Any,0)
        $answer=$udp.Receive([ref]$peer)
        return ($answer.Length -gt 12 -and $answer[0] -eq 0x47 -and $answer[1] -eq 0x51)
    } catch [Net.Sockets.SocketException] {return $false}
    finally {$udp.Dispose()}
}
function Get-SelectedInternetRoute([string]$destination) {
    Find-NetRoute -RemoteIPAddress $destination -ErrorAction SilentlyContinue |
        Where-Object DestinationPrefix | Select-Object -First 1
}
function Assert-NoSurfsharkConflict([string]$endpoint) {
    foreach ($destination in @('1.1.1.1','203.0.113.1',$endpoint)) {
        $selected = Get-SelectedInternetRoute $destination
        if ($selected.InterfaceAlias -match 'Surfshark') {
            $script:diagnosis='vpn-conflict'
            throw 'Surfshark controls the active route. Disconnect Surfshark before starting or reconnecting Taiwan TUN.'
        }
    }
}
function Get-TunnelAddress {
    $selected = Get-SelectedInternetRoute '1.1.1.1'
    if ($selected.InterfaceAlias -notmatch 'sing.?box|wintun|v2ray|^tun') { return }
    $idx=$selected.InterfaceIndex
    Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $idx | Where-Object {$_.IPAddress -notlike '169.254.*'} | Select-Object -First 1
}
function Start-TunClient($root) {
    Start-Process -FilePath (Join-Path $root 'v2rayN.exe') -WorkingDirectory $root -WindowStyle Hidden
    $deadline=(Get-Date).AddSeconds(48)
    do {
        Start-Sleep -Seconds 2
        $addr=Get-TunnelAddress
        if($addr){return $addr}
    }while((Get-Date) -lt $deadline)
    throw 'No active v2rayN TUN route was detected.'
}
function IpNumber([string]$s) {
    $bytes=[Net.IPAddress]::Parse($s).GetAddressBytes()
    [array]::Reverse($bytes)
    return [int64][BitConverter]::ToUInt32($bytes,0)
}
function IpText([int64]$n) {
    $bytes=[BitConverter]::GetBytes([uint32]$n)
    [array]::Reverse($bytes)
    return [Net.IPAddress]::new($bytes).ToString()
}
function RangesOutside([string]$address) {
    # Exclude IPv4 loopback, and exactly one additional address.
    $n=IpNumber $address
    foreach ($range in @(@(1L,2130706431L),@(2147483648L,4294967294L))) {
        $low,$high=$range
        if ($n -lt $low -or $n -gt $high) { "$(IpText $low)-$(IpText $high)" }
        else {
            if ($n -gt $low) {"$(IpText $low)-$(IpText ($n-1))"}
            if ($n -lt $high) {"$(IpText ($n+1))-$(IpText $high)"}
        }
    }
}
function Proxy-Address($root) {
    $x=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'binConfigs\config.json') | ConvertFrom-Json
    $out=@($x.outbounds | Where-Object tag -eq 'proxy')
    if($out.Count -ne 1 -or $out[0].protocol -ne 'vless' -or $out[0].streamSettings.security -ne 'reality'){throw 'Select the Taiwan VLESS / REALITY node in v2rayN.'}
    $destination = if ($out[0].settings.address) {$out[0].settings} else {@($out[0].settings.vnext)}
    $destination = @($destination)
    if($destination.Count -ne 1 -or $destination[0].port -ne 443){throw 'The selected v2rayN node must use port 443.'}
    Assert-IPv4 $destination[0].address
    return $destination[0].address
}
function Assert-GuardRules([string]$endpoint) {
    $profiles=@(Get-NetFirewallProfile -PolicyStore ActiveStore)
    if ($profiles.Count -ne 3 -or @($profiles | Where-Object {$_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False'}).Count) {
        throw 'Windows Firewall cannot enforce local rules'
    }
    $rules = @(Get-NetFirewallRule -Group $group -PolicyStore ActiveStore | Where-Object {
        $_.Enabled -eq 'True' -and $_.Direction -eq 'Outbound' -and $_.Action -eq 'Block' -and $_.Profile -eq 'Any'
    })
    if (Compare-Object @("$group-V4","$group-V6","$group-NIC") @($rules.Name)) {throw 'Existing TUN guard is incomplete.'}
    $v4 = $rules | Where-Object Name -eq "$group-V4" | Get-NetFirewallAddressFilter
    $v6 = $rules | Where-Object Name -eq "$group-V6" | Get-NetFirewallAddressFilter
    $nic = $rules | Where-Object Name -eq "$group-NIC"
    $addresses = $nic | Get-NetFirewallAddressFilter
    $aliases = @(($nic | Get-NetFirewallInterfaceFilter).InterfaceAlias)
    $expected = @(RangesOutside $endpoint)
    if ((Compare-Object $expected @($v4.RemoteAddress)) -or (Compare-Object $expected @($addresses.RemoteAddress))) {
        throw 'The selected VPS does not match the existing firewall guard.'
    }
    if ($v6.RemoteAddress -notcontains '::2-feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff' -or $v6.LocalAddress -notcontains 'Any' -or $addresses.LocalAddress -notcontains 'Any') {
        throw 'Unexpected IP scope on the existing guard.'
    }
    foreach ($adapter in @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')) {
        if ($adapter.Name -notin $aliases) {throw 'A physical adapter is outside the existing firewall guard.'}
    }
    $address=Get-TunnelAddress
    if ($address -and (Compare-Object @(RangesOutside $address.IPAddress) @($v4.LocalAddress))) {
        throw 'Unexpected tunnel address. Guard remains enabled.'
    }
}

function Invoke-GuardOperation {
if ($Restore) {
    if(Test-Path -LiteralPath $stateFile){Restore-Network}
    return
}
if ($Recover -or $AutoCheck -or $EnableAuto) {
    if (!(Test-Path -LiteralPath $stateFile -PathType Leaf)) {
        if ($AutoCheck) {return}
        throw 'No managed TUN session to recover.'
    }
    if (Get-ScheduledTask -TaskName $watchdog -ErrorAction SilentlyContinue) {throw 'A TUN transition is in progress.'}
    $saved = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $root = $saved.root
    try {
        $script:diagnosis='profile-invalid'
        $vps = Proxy-Address $root
        $script:diagnosis='guard-invalid'
        Assert-GuardRules $vps
        $script:diagnosis='checking'
    } catch {
        Set-GuardHealth 'blocked' 1
        throw
    }
    if ($EnableAuto) {
        Install-GuardMonitor $root
        Log 'Automatic guarded TUN checks enabled.'
        return
    }
    $failures=0
    if ($AutoCheck -and (Test-Path -LiteralPath $healthFile)) {
        $health=Get-Content -Raw -LiteralPath $healthFile | ConvertFrom-Json
        $failures=[int]$health.failures
    }
    try {
        Assert-NoSurfsharkConflict $vps
        $script:diagnosis='route-error'
        Sync-ManagedRoute $vps
        $script:diagnosis='checking'
        $hasTunnel=[bool](Get-TunnelAddress)
        if ($hasTunnel) {
            if (Wait-TaiwanEgress 'https://www.cloudflare.com/cdn-cgi/trace' 'Existing TUN' -CheckExisting) {
                # A single fresh handshake can fail while established traffic is fine.
                $null=Test-RelayPort $vps
                Set-GuardHealth 'healthy'
                return
            }
            Log 'Three egress probes failed. Checking the path before restarting.'
        } elseif ($AutoCheck) {
            # Allow roaming or a just-started TUN to settle without stopping the client.
            foreach ($attempt in 1..2) {
                Start-Sleep -Seconds 3
                if (Get-TunnelAddress) {return}
            }
        }
        $script:diagnosis=Get-LinkFailure $root $hasTunnel
        if ($script:diagnosis -eq 'vm-path') {
            # Restarting the local client cannot restore an unreachable upstream.
            Set-GuardHealth 'blocked' 0
            if ($health.reason -ne 'vm-path') {Log 'VM TCP 443 unreachable. Keeping the guard and retrying next minute.'}
            if ($AutoCheck) {return}
            throw 'VM TCP 443 unreachable. Guard remains active.'
        }
        if ($AutoCheck -and $health.retryAfter -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) {return}
        if (!(Test-Path -LiteralPath $stateFile) -or (Get-ScheduledTask -TaskName $watchdog -ErrorAction SilentlyContinue)) {
            throw 'The guard changed during connection checks.'
        }
        Assert-NoSurfsharkConflict $vps
        Assert-GuardRules $vps
        if ($AutoCheck) {
            $pinned=Get-Content -LiteralPath (Join-Path $guard 'client.sha256') -TotalCount 1
            if ((Get-FileHash -LiteralPath (Join-Path $root 'v2rayN.exe')).Hash -ne $pinned) {
                $script:diagnosis='client-changed'
                throw 'The v2rayN executable changed. Re-enable automatic checks from the panel.'
            }
        }
        Set-GuardHealth 'recovering' $failures
        Log "Recovering TUN with existing firewall guard still active ($script:diagnosis)."
        Stop-Client $root
        Set-Tun $root $true
        $null = Start-TunClient $root
        Assert-GuardRules $vps
        Wait-TaiwanEgress 'https://www.cloudflare.com/cdn-cgi/trace' 'Recovered DNS/HTTPS'
        Set-GuardHealth 'healthy'
        Log 'RECOVERED: Taiwan route verified; existing guard preserved.'
        return
    } catch {
        Set-GuardHealth 'blocked' ($failures+1)
        Log ("FAILED: "+$_.Exception.Message)
        throw
    }
}
if(@(Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object {$_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False'}).Count){throw 'Windows Firewall cannot enforce local rules'}
Assert-IPv4 $vps
Assert-NoSurfsharkConflict $vps
$current=@(Get-Process v2rayN)
if($current.Count -ne 1){throw 'Expected exactly one running v2rayN client'}
$root=Split-Path -Parent $current[0].Path
$cfg=[IO.File]::ReadAllText((Join-Path $root 'guiConfigs\guiNConfig.json')) | ConvertFrom-Json
if ((Proxy-Address $root) -ne $vps){throw 'The selected v2rayN node does not match the Taiwan VM IP.'}
if($cfg.TunModeItem.EnableTun){throw 'Disable the standalone v2rayN TUN first.'}
$keys=@('AutoRoute','StrictRoute','Stack','Mtu','EnableIPv6Address','EnableLegacyProtect')
foreach ($key in $keys) {
    if ($key -notin $cfg.TunModeItem.PSObject.Properties.Name) {throw 'Unsupported v2rayN settings. Use the version from Setup-Taiwan-TUN.cmd.'}
}
$options=$cfg.TunModeItem | Select-Object -Property $keys
if(Test-Path -LiteralPath $stateFile){throw 'Guard already active or awaiting recovery'}
if(Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue){throw 'Guard rules already exist'}
if((Get-ScheduledTask -TaskName $watchdog -ErrorAction SilentlyContinue) -or (Get-ScheduledTask -TaskName $normalStart -ErrorAction SilentlyContinue)){throw 'Guard task names already in use'}
if (!(Test-Path -LiteralPath $guard)) { $null=New-Item -ItemType Directory -Path $guard }
Copy-Item -LiteralPath $PSCommandPath -Destination $recovery -Force
$who=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$action=New-ScheduledTaskAction -Execute (Join-Path $root 'v2rayN.exe') -WorkingDirectory $root
$limited=New-ScheduledTaskPrincipal -UserId $who -RunLevel Limited -LogonType Interactive
$null=Register-ScheduledTask -TaskName $normalStart -Action $action -Principal $limited
@{root=$root;tun=$false;previousOptions=$options} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $stateFile -Encoding UTF8
try {
    Sync-ManagedRoute $vps
    # Protect the physical uplinks before the first client restart.
    $rule=@{Direction='Outbound';Action='Block';Profile='Any';Group=$group;PolicyStore='PersistentStore';Enabled='True'}
    $remote=@(RangesOutside $vps)
    $physical=@(Get-NetAdapter -Physical | Where-Object Status -ne 'Not Present' | Select-Object -ExpandProperty Name)
    if(!$physical.Count){throw 'No physical network adapters found'}
    $null=New-NetFirewallRule @rule -Name "$group-NIC" -DisplayName "$group physical interfaces" -InterfaceAlias $physical -RemoteAddress $remote
    $null=New-NetFirewallRule @rule -Name "$group-V6" -DisplayName "$group IPv6 guard" -RemoteAddress '::2-feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'
    if (@(Get-NetFirewallRule -Group $group -PolicyStore ActiveStore | Where-Object {$_.Enabled -eq 'True' -and $_.Action -eq 'Block'}).Count -ne 2) {
        throw 'Physical interface protection is not ready.'
    }
    Stop-Client $root
    Set-Tun $root $true
    $address=Start-TunClient $root
    $local=@(RangesOutside $address.IPAddress)
    $null=New-NetFirewallRule @rule -Name "$group-V4" -DisplayName "$group physical IPv4 guard" -LocalAddress $local -RemoteAddress $remote
    Assert-GuardRules $vps
    Install-GuardMonitor $root
    Wait-TaiwanEgress 'https://1.1.1.1/cdn-cgi/trace' 'Protected numeric IPv4'
    Wait-TaiwanEgress 'https://www.cloudflare.com/cdn-cgi/trace' 'Protected DNS/HTTPS'
    Log 'Hostname and numeric IPv4 HTTPS egress verified; public IPv6 explicitly blocked.'
    Stop-Client $root
    Start-Sleep -Seconds 2
    if(!(Test-Blocked 'https://1.1.1.1/') -or !(Test-Blocked 'https://8.8.8.8/') -or !(Test-Blocked 'https://[2606:4700:4700::1111]/' '-6')){throw 'Unexpected direct connection after stopping TUN'}
    if(Test-DnsAnswer){throw 'Physical UDP DNS succeeded with the proxy stopped'}
    Log 'Core stopped: direct UDP DNS probe received no answer.'
    Log 'Core stopped: independent numeric IPv4 and IPv6 probes could not connect.'
    $restored=Start-TunClient $root
    if($restored.IPAddress -ne $address.IPAddress){throw 'TUN address changed after restart'}
    Wait-TaiwanEgress 'https://www.cloudflare.com/cdn-cgi/trace' 'Post-interruption DNS/HTTPS'
    Set-GuardHealth 'healthy'
    Log 'COMMITTED: Taiwan route restored with persistent guard and automatic recovery.'
} catch {
    Log ("FAILED: "+$_.Exception.Message)
    Set-GuardHealth 'blocked' 1
    throw
}
}

# Serialize panel actions and scheduled checks, including across desktop sessions.
if (!(Test-Path -LiteralPath $guard)) {
    if ($AutoCheck -or $Restore) {exit}
    $null=New-Item -ItemType Directory -Path $guard -Force
}
$lockPath=Join-Path $guard 'operation.lock'
$deadline=(Get-Date).AddSeconds(150)
$lock=$null
while (!$lock) {
    try {
        $lock=[IO.File]::Open($lockPath,'OpenOrCreate','ReadWrite','None')
    } catch [IO.IOException] {
        if ($AutoCheck) {exit}
        if ((Get-Date) -ge $deadline) {throw 'Another TUN operation is still running.'}
        Start-Sleep -Milliseconds 400
    }
}
try {
    Invoke-GuardOperation
} finally {
    $lock.Dispose()
}
if ($EnableAuto -and (Test-Path -LiteralPath $stateFile)) {
    Start-ScheduledTask -TaskName $monitor
}
