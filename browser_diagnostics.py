"""Read a neutral network test page in a disposable Brave profile."""

import ipaddress
import json
import re
import subprocess
import sys
import time
import urllib.request


def verify_privacy_signals(command, expected_language):
    result = command("Runtime.evaluate", expression="""(async () => {
        const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        const script = URL.createObjectURL(new Blob([
            'postMessage(Intl.DateTimeFormat().resolvedOptions().timeZone)'
        ], {type: 'text/javascript'}));
        const worker = new Worker(script);
        const peer = new RTCPeerConnection({iceServers: []});
        try {
            const workerZone = await new Promise((resolve, reject) => {
                worker.onmessage = event => resolve(event.data);
                worker.onerror = reject;
            });
            const iceComplete = new Promise(resolve => {
                peer.onicegatheringstatechange = () => {
                    if (peer.iceGatheringState === 'complete') resolve(true);
                };
            });
            peer.createDataChannel('privacy-check');
            await peer.setLocalDescription(await peer.createOffer());
            const iceFinished = await Promise.race([
                iceComplete, new Promise(resolve => setTimeout(() => resolve(false), 4500))
            ]);
            return {
                geolocation: (await navigator.permissions.query({name: 'geolocation'})).state,
                languages: Array.from(navigator.languages),
                timezone: timeZone,
                workerTimezone: workerZone,
                iceFinished,
                hostCandidate: /(?:^|\\n)a=candidate:.* typ host(?:\\s|$)/m.test(peer.localDescription.sdp),
            };
        } finally {
            peer.close();
            worker.terminate();
            URL.revokeObjectURL(script);
        }
    })()""", awaitPromise=True, returnByValue=True)
    signals = result.get("result", {}).get("value")
    if not isinstance(signals, dict):
        raise RuntimeError("Brave 無法完成定位、語言及時區檢查。")
    if signals.get("geolocation") != "denied":
        raise RuntimeError("Brave 未封鎖網站定位權限。")
    languages = [language.lower() for language in signals.get("languages", [])]
    expected = expected_language.lower()
    if not languages or languages[0] != expected or any(
        language not in {expected, expected.split("-")[0]} for language in languages
    ):
        raise RuntimeError("Brave 提供的網站語言與專用設定檔不符。")
    if signals.get("hostCandidate"):
        raise RuntimeError("Brave WebRTC 傳回本機候選位址。")
    print(f"Geolocation denied. Browser language: {expected_language}.", flush=True)
    if signals.get("iceFinished"):
        print("WebRTC gathering completed without host candidates.", flush=True)
    else:
        print("No WebRTC host candidates observed within the diagnostic window.", flush=True)
    if signals.get("timezone") == signals.get("workerTimezone") == "Asia/Taipei":
        print("Website and worker see Asia/Taipei from Windows.", flush=True)
    elif signals.get("timezone") or signals.get("workerTimezone"):
        print("Windows time zone is visible to website scripts.", flush=True)


def probe_page(arguments, profile, url, sdk, *, expected_language=None, expected_ips=None):
    # Use the WebSocket package from the configured Cloud CLI. No test control
    # port is opened when the real browser shortcut is used.
    sys.path.append(str(sdk / "lib/third_party"))
    import websocket

    browser = subprocess.Popen(
        [*arguments, "--headless", "--remote-debugging-port=0", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    connection = None
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 16
        while browser.poll() is None and time.monotonic() < deadline:
            try:
                port = int((profile / "DevToolsActivePort").read_text().splitlines()[0])
                with direct.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as reply:
                    target = next(page for page in json.load(reply) if page["type"] == "page")
                target_path = target["webSocketDebuggerUrl"].split("/devtools/page/", 1)[1]
                endpoint = f"ws://127.0.0.1:{port}/devtools/page/{target_path}"
                connection = websocket.create_connection(
                    endpoint, timeout=3, suppress_origin=True, http_no_proxy=["127.0.0.1"],
                )
                break
            except (OSError, ValueError, IndexError, StopIteration, websocket.WebSocketException):
                time.sleep(0.2)
        if connection is None:
            raise RuntimeError("Brave did not open its local diagnostic interface.")

        sequence = 0

        def command(method, **arguments):
            nonlocal sequence
            sequence += 1
            connection.send(json.dumps({"id": sequence, "method": method, "params": arguments}))
            while True:
                event = json.loads(connection.recv())
                if event.get("id") == sequence:
                    if "error" in event:
                        raise RuntimeError(f"Brave {method}: {event['error']['message']}")
                    return event.get("result", {})

        connection.settimeout(12)
        navigation = command("Page.navigate", url=url)
        if error := navigation.get("errorText"):
            return None, error
        connection.settimeout(3)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = command("Runtime.evaluate", expression="document.body?.innerText", returnByValue=True)
            body = result.get("result", {}).get("value") or ""
            if country := re.search(r"(?m)^loc=([A-Z]{2})\s*$", body):
                if expected_ips is not None:
                    reported = re.search(r"(?m)^ip=(\S+)\r?$", body)
                    if reported is None or ipaddress.ip_address(reported[1]) not in expected_ips:
                        raise RuntimeError("Brave 實際出口 IP 與台灣 VM 的外部 IP 不符。")
                if expected_language:
                    connection.settimeout(8)
                    verify_privacy_signals(command, expected_language)
                return country[1], None
            time.sleep(0.2)
        raise RuntimeError("Brave's IP test page did not report a result.")
    except websocket.WebSocketException as error:
        raise RuntimeError(f"Brave diagnostic connection: {error}") from error
    finally:
        if connection is not None:
            try:
                connection.send(json.dumps({"id": 9999, "method": "Browser.close"}))
            except (OSError, websocket.WebSocketException):
                pass
            connection.shutdown()
        try:
            browser.wait(timeout=4)
        except subprocess.TimeoutExpired:
            browser.terminate()
            browser.wait(timeout=4)
