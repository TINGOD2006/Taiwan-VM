param([switch]$Restore, [string]$VpsAddress)
$ErrorActionPreference = 'Stop'
$guard = Join-Path $env:ProgramFiles 'TaiwanVpsGuard'
$stateFile = Join-Path $guard 'state.json'
$recovery = Join-Path $guard 'Restore.ps1'
$group = 'TaiwanVpsGuard'
$watchdog = 'TaiwanVpsGuard-Rollback'
$normalStart = 'TaiwanVpsGuard-RestoreClient'
$admin = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (!$admin.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator permission is required.' }
function Log($message) { Add-Content -LiteralPath (Join-Path $guard 'status.log') -Value ("{0:s} {1}" -f (Get-Date),$message) }
function Set-Tun($root, [bool]$enabled) {
    $path = Join-Path $root 'guiConfigs\guiNConfig.json'
    $json = [IO.File]::ReadAllText($path) | ConvertFrom-Json
    $json.TunModeItem.EnableTun = $enabled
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
function Restore-Network {
    $saved=Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    Get-NetFirewallRule -PolicyStore PersistentStore -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Stop-Client $saved.root
    Set-Tun $saved.root ([bool]$saved.tun)
    Start-ScheduledTask -TaskName $normalStart
    Start-Sleep -Seconds 2
    Unregister-ScheduledTask -TaskName $watchdog -Confirm:$false -ErrorAction SilentlyContinue
    Log 'Restored original TUN setting and removed only TaiwanVpsGuard rules.'
    Remove-Item -LiteralPath $stateFile
    Unregister-ScheduledTask -TaskName $normalStart -Confirm:$false -ErrorAction SilentlyContinue
}
if ($Restore) {
    if(Test-Path -LiteralPath $stateFile){Restore-Network}
    exit
}
$parsedAddress = $null
if ($VpsAddress -notmatch '^(\d{1,3}\.){3}\d{1,3}$' -or ![Net.IPAddress]::TryParse($VpsAddress, [ref]$parsedAddress) -or $parsedAddress.ToString() -ne $VpsAddress) {
    throw 'Start the guard from Manage-Taiwan-TUN.cmd with a verified VPS IPv4.'
}
$vps = $VpsAddress
if (Test-Path -LiteralPath $guard) {
    if ((Get-Item -LiteralPath $guard).Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Unexpected guard path'}
    if(Test-Path -LiteralPath $stateFile){throw 'Guard already active or awaiting recovery'}
} else { $null=New-Item -ItemType Directory -Path $guard }
Copy-Item -LiteralPath $PSCommandPath -Destination $recovery -Force
function Wait-TaiwanEgress([string]$url,[string]$phase) {
    # An installed TUN route can precede a working Windows DNS resolver.
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    $attempt = 0
    do {
        $attempt++
        $result = & "$env:SystemRoot\System32\curl.exe" --disable --noproxy '*' -4 -fs --connect-timeout 6 --max-time 10 $url
        $code = $LASTEXITCODE
        if ($code -eq 0) {
            $trace = $result -join [Environment]::NewLine
            if ($trace -notmatch "(?m)^ip=$([regex]::Escape($vps))\s*$" -or $trace -notmatch '(?m)^loc=TW\s*$') {
                throw "$phase returned an unexpected egress; aborting."
            }
            Log "$phase passed on attempt $attempt."
            return
        }
        Log "$phase waiting for tunnel/DNS (attempt $attempt, curl $code)."
        Start-Sleep -Seconds 2
    } while ($deadline.Elapsed.TotalSeconds -lt 42)
    throw "$phase timed out waiting for a verified Taiwan exit (curl $code)."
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
function Get-TunnelAddress {
    $routes=@(Get-NetRoute -AddressFamily IPv4 -PolicyStore ActiveStore | Where-Object {
        $_.InterfaceAlias -match 'sing.?box|wintun|v2ray|^tun' -and $_.DestinationPrefix -match '^(0\.0\.0\.0/(0|1)|128\.0\.0\.0/1|0\.0\.0\.0/2)$'
    })
    if(!$routes.Count){return}
    $idx=$routes[0].InterfaceIndex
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
$current=@(Get-Process v2rayN)
if($current.Count -ne 1){throw 'Expected exactly one running v2rayN client'}
$root=Split-Path -Parent $current[0].Path
$cfg=Get-Content -Raw -LiteralPath (Join-Path $root 'guiConfigs\guiNConfig.json') | ConvertFrom-Json
$x=Get-Content -Raw -LiteralPath (Join-Path $root 'binConfigs\config.json') | ConvertFrom-Json
$out=@($x.outbounds | Where-Object tag -eq 'proxy')
if($out.Count -ne 1 -or $out[0].protocol -ne 'vless' -or $out[0].streamSettings.security -ne 'reality'){throw 'Select the Taiwan VLESS / REALITY node in v2rayN.'}
$destination = if ($out[0].settings.address) {$out[0].settings} else {@($out[0].settings.vnext)}
$destination = @($destination)
if($destination.Count -ne 1 -or $destination[0].address -ne $vps -or $destination[0].port -ne 443){throw 'The selected v2rayN node does not match the Taiwan VM IP and port 443.'}
if($cfg.TunModeItem.EnableTun -or !$cfg.TunModeItem.AutoRoute -or !$cfg.TunModeItem.StrictRoute){throw 'Unexpected initial TUN settings'}
if(@(Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object {$_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False'}).Count){throw 'Windows Firewall cannot enforce local rules'}
if(Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue){throw 'Guard rules already exist'}
if((Get-ScheduledTask -TaskName $watchdog -ErrorAction SilentlyContinue) -or (Get-ScheduledTask -TaskName $normalStart -ErrorAction SilentlyContinue)){throw 'Guard task names already in use'}
$who=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$action=New-ScheduledTaskAction -Execute (Join-Path $root 'v2rayN.exe') -WorkingDirectory $root
$limited=New-ScheduledTaskPrincipal -UserId $who -RunLevel Limited -LogonType Interactive
$null=Register-ScheduledTask -TaskName $normalStart -Action $action -Principal $limited
@{root=$root;tun=$false} | ConvertTo-Json | Set-Content -LiteralPath $stateFile
$sysPs=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
try {
    $recoverAction=New-ScheduledTaskAction -Execute $sysPs -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Restore' -f $recovery)
    $when=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(7)
    $high=New-ScheduledTaskPrincipal -UserId $who -RunLevel Highest -LogonType Interactive
    $opts=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $null=Register-ScheduledTask -TaskName $watchdog -Principal $high -Trigger $when -Action $recoverAction -Settings $opts
    Log 'Recovery task armed. Switching existing global v2rayN profile to TUN.'
    Stop-Client $root
    Set-Tun $root $true
    $address=Start-TunClient $root
    $rule=@{Direction='Outbound';Action='Block';Profile='Any';Group=$group;PolicyStore='PersistentStore';Enabled='True'}
    $local=@(RangesOutside $address.IPAddress)
    $remote=@(RangesOutside $vps)
    $null=New-NetFirewallRule @rule -Name "$group-V4" -DisplayName "$group physical IPv4 guard" -LocalAddress $local -RemoteAddress $remote
    $null=New-NetFirewallRule @rule -Name "$group-V6" -DisplayName "$group IPv6 guard" -RemoteAddress '::2-feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff'
    $physical=@(Get-NetAdapter -Physical | Where-Object Status -ne 'Not Present' | Select-Object -ExpandProperty Name)
    if(!$physical.Count){throw 'No physical network adapters found'}
    $null=New-NetFirewallRule @rule -Name "$group-NIC" -DisplayName "$group physical interfaces" -InterfaceAlias $physical -RemoteAddress $remote
    if(@(Get-NetFirewallRule -Group $group -PolicyStore ActiveStore | Where-Object {$_.Enabled -eq 'True' -and $_.Action -eq 'Block'}).Count -ne 3){throw 'Firewall rules missing from ActiveStore'}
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
    Log 'COMMITTED: Taiwan route restored with persistent guard.'
    Unregister-ScheduledTask -TaskName $watchdog -Confirm:$false
} catch {
    Log ("FAILED: "+$_.Exception.Message)
    Restore-Network
    throw
}
