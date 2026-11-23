"""Read a neutral network test page in a disposable Brave profile."""

import json
import re
import subprocess
import sys
import time
import urllib.request


def probe_page(arguments, profile, url, sdk):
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
