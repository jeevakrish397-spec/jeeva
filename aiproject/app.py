"""
=====================================================================
⚡ AI SMART HOME ECOSYSTEM HUB — PRODUCTION DEPLOYMENT
=====================================================================
Flask server that:
  1. Serves the mobile-responsive control console (templates/index.html)
  2. Exposes /api/command to receive voice, chat, and gesture inputs
     and forwards them asynchronously to the ESP32 listener node.
  3. Auto-starts an Ngrok tunnel on boot so the console is reachable from
     any phone/tablet over a public HTTPS URL, and prints a scannable QR code.

Target Location Structure: F:\\aiproject\\app.py
=====================================================================
"""

import os
import sys
import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, render_template, request, jsonify
from pyngrok import ngrok, conf

# =====================================================================
# ⚡ HARDCODED SYSTEM ARCHITECTURE INTEGRATION (IP & ROUTE LOADED)
# =====================================================================
ESP32_HOST = os.environ.get("ESP32_HOST", "192.168.1.50")  # Set this to your ESP32 address
ESP32_PORT = 80                   # Standard Web Server port
ESP32_COMMAND_PATH = "/"          # Mapped to the root endpoint of ESP32
LOCAL_PORT = 5000                 # Local Python server port
NGROK_REGION = "us"               # Default tunnel region region

app = Flask(__name__)

# --------------------------------------------------------------------------
# Asynchronous Dispatch Queue -> ESP32 Pipeline
# Keeps the UI fast and non-blocking even if local Wi-Fi drops packet frames.
# --------------------------------------------------------------------------
_command_queue = queue.Queue()
_executor = ThreadPoolExecutor(max_workers=4)
_last_status = {"ok": True, "detail": "System Idle", "ts": time.time()}
_status_lock = threading.Lock()


def _send_to_esp32(payload: dict) -> None:
    """Runs in a worker thread. Posts the command parameters to ESP32."""
    raw_command = payload.get("command", "")
    
    # Standard numerical conversion for simple gesture/button integer transmissions
    target_int = -1
    
    # 🎯 Natural Language Alias Engine Lookup Matrix Array (Tamil/English Sync)
    if "bedroom light" in raw_command or "light one" in raw_command or "hall light on pannu" in raw_command:
        target_int = 1
    elif "fan" in raw_command or "light two" in raw_command or "fan on pannu" in raw_command:
        target_int = 2
    elif "hall light" in raw_command or "light three" in raw_command:
        target_int = 3
    elif "tv" in raw_command or "television" in raw_command or "light four" in raw_command:
        target_int = 4
    elif "all off" in raw_command or "turn off everything" in raw_command or "off" in raw_command:
        target_int = 5
        
    # Check simple digits for direct raw button payload triggers
    if raw_command.isdigit():
        target_int = int(raw_command)

    if target_int != -1:
        # Build the final transmission target HTTP query route string
        url = f"http://{ESP32_HOST}:{ESP32_PORT}{ESP32_COMMAND_PATH}?fingers={target_int}"
        print(f"[TRANSMITTING TO ESP32]: URL -> {url}")
        
        try:
            resp = requests.get(url, timeout=0.15)
            ok = resp.status_code < 400
            detail = f"ESP32 Channel {target_int} successfully triggered"
        except requests.exceptions.RequestException as exc:
            ok = False
            detail = f"ESP32 Unreachable: Check connection to local Wi-Fi network"
            print(f"[ERROR]: {detail}")
    else:
        ok = False
        detail = f"Invalid speech command pattern: '{raw_command}'"
        print(f"[WARNING]: {detail}")

    with _status_lock:
        _last_status.update({"ok": ok, "detail": detail, "ts": time.time()})


def _queue_worker() -> None:
    while True:
        payload = _command_queue.get()
        try:
            _executor.submit(_send_to_esp32, payload)
        finally:
            _command_queue.task_done()


threading.Thread(target=_queue_worker, daemon=True).start()


# --------------------------------------------------------------------------
# Flask Endpoints
# --------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/command", methods=["POST"])
def api_command():
    data = request.get_json(silent=True) or {}
    command = data.get("command", "").strip().lower()
    source = data.get("source", "ui")

    if not command:
        return jsonify({"accepted": False, "error": "empty command"}), 400

    # ⏱️ Non-Blocking Asynchronous Timer Parsing Logic Block
    duration = 0
    words = command.split()
    for word in words:
        if word.isdigit():
            duration = int(word)
            break

    payload = {"command": command, "source": source, "ts": time.time()}
    
    if duration > 0:
        # Schedule background timer execution loop so main thread is unblocked
        print(f"[TIMER SETUP]: Activating automatic device cut-off in {duration} seconds...")
        _command_queue.put(payload)
        
        def deferred_turn_off():
            print("[TIMER TRIGGER]: Time window expired. Disabling all LED channels instantly...")
            _command_queue.put({"command": "5", "source": "timer", "ts": time.time()})
            
        timer_worker = threading.Timer(duration, deferred_turn_off)
        timer_worker.daemon = True
        timer_worker.start()
        
        return jsonify({"accepted": True, "queued": payload, "timer_active": True, "delay": duration})

    _command_queue.put(payload)
    return jsonify({"accepted": True, "queued": payload})


@app.route("/api/status")
def api_status():
    with _status_lock:
        return jsonify(_last_status)


# --------------------------------------------------------------------------
# Automated Ngrok Tunnel Core Engine Setup
# --------------------------------------------------------------------------
def start_tunnel() -> str:
    authtoken = os.environ.get("NGROK_AUTHTOKEN")
    if authtoken:
        conf.get_default().region = NGROK_REGION
        ngrok.set_auth_token(authtoken)
    else:
        print(
            "\n[warn] NGROK_AUTHTOKEN is not configured in local environment! "
            "Please run: set NGROK_AUTHTOKEN=your_token_here before booting up app.py",
            file=sys.stderr,
        )

    tunnel = ngrok.connect(LOCAL_PORT, "http")
    public_url = tunnel.public_url

    print("\n" + "=" * 60)
    print(" 🔥 SMART ASSISTANT HUB — GLOBAL MOBILE LINK")
    print("=" * 60)
    print(f" Local Host:   http://127.0.0.1:{LOCAL_PORT}")
    print(f" Public Link:  {public_url}")
    print("=" * 60)
    print(" Scan this QR code with any mobile device to start using voice control:")
    print("=" * 60 + "\n")

    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(public_url)
        qr.make()
        qr.print_ascii(invert=True)
    except ImportError:
        print(" (install `qrcode[pil]` to auto-render a scannable QR code on screen)")

    return public_url


if __name__ == "__main__":
    public_url = start_tunnel()
    try:
        app.run(host="0.0.0.0", port=LOCAL_PORT, threaded=True)
    finally:
        ngrok.disconnect(public_url)
        ngrok.kill()
        
