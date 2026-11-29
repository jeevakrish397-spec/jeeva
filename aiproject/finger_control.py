"""
==================================================================
⚡ AI SMART HOME HUB & GESTURE CONTROLLER — UPGRADED MULTI-NODE
==================================================================
Target File System Location Structure: F:\\aiproject\\finger_control.py
==================================================================
"""

import os
import re
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor

import cv2
import requests
from flask import Flask, request, jsonify, render_template_string
from pyngrok import ngrok, conf

# ------------------------------------------------------------------
# 1. HARDCODED NETWORK INFRASTRUCTURE PARAMETERS
# ------------------------------------------------------------------
ESP32_IP = os.environ.get("ESP32_HOST", "192.168.1.50")  # Set this to your ESP32 address`r`nESP32_BASE_URL = f"http://{ESP32_IP}/"
ESP32_CMD_PARAM = "cmd"          
LOCAL_PORT = 5000                 
NGROK_REGION = "us"

NGROK_DIRECT_TOKEN = os.environ.get("NGROK_AUTHTOKEN", "")

# ------------------------------------------------------------------
# 2. HARDCODED CHANNEL / ALIAS MAPPING SPECIFICATION
# ------------------------------------------------------------------
CHANNEL_LABELS = {
    1: "Bedroom Light",
    2: "Fan",
    3: "Hall Light",
    4: "TV",
    0: "All Off",
}

ALIASES = {
    "bedroom light": 1, "light one": 1, "bedroom": 1, "led 1": 1, "one": 1,
    "hall light": 3, "light three": 3, "hall": 3, "led 3": 3, "three": 3,
    "light four": 4, "television": 4, "led 4": 4, "four": 4, "tv": 4,
    "light two": 2, "led 2": 2, "two": 2, "fan": 2,
}
_ALIAS_KEYS_SORTED = sorted(ALIASES.keys(), key=len, reverse=True)

DURATION_RE = re.compile(r"(\d+)\s*(second|seconds|sec|secs|minute|minutes|min|mins)")
OFF_WORD_RE = re.compile(r"\b(off|disable|turn off|shut off|kill)\b")

app = Flask(__name__)

_dispatch_pool = ThreadPoolExecutor(max_workers=4)
_status_lock = threading.Lock()
_last_status = {"ok": True, "detail": "System Engine Initialized", "channel": None, "ts": time.time()}
_active_timers = []
_timers_lock = threading.Lock()


def _post_status(ok: bool, detail: str, channel):
    with _status_lock:
        _last_status.update({"ok": ok, "detail": detail, "channel": channel, "ts": time.time()})


def _send_channel_sync(channel: int):
    try:
        url = ESP32_BASE_URL
        print(f"[DISPATCH ENGINE ACTION]: Pushing Request -> {url}?{ESP32_CMD_PARAM}={channel}")
        resp = requests.get(url, params={ESP32_CMD_PARAM: channel}, timeout=5)
        ok = resp.status_code < 400
        detail = f"ESP32 Link Secure! Code {resp.status_code}"
    except requests.exceptions.RequestException as exc:
        ok = False
        detail = "ESP32 Offline Check: Device Unreachable"
        print(f"[DEVICE ERROR]: {exc}")
    _post_status(ok, detail, channel)


def send_channel(channel: int):
    _dispatch_pool.submit(_send_channel_sync, channel)


def schedule_auto_off(off_cmd: int, delay_seconds: float):
    timer = threading.Timer(delay_seconds, send_channel, args=[off_cmd])
    timer.daemon = True
    with _timers_lock:
        _active_timers.append(timer)
    timer.start()
    return timer


def parse_voice_command(raw_text: str):
    text = raw_text.lower().strip()
    channels = set()
    matched_aliases = []

    is_off = bool(OFF_WORD_RE.search(text))
    
    # Check for "All On"
    if "all on" in text or "everything on" in text or "turn on all" in text:
        return [99], None, ["all on"]
    
    # Check for "All Off"
    if is_off and ("all" in text or "everything" in text):
        return [0], None, ["all off"]

    # Scan for multiple devices in a single sentence
    for key in _ALIAS_KEYS_SORTED:
        if key in text and ALIASES[key] != 0:
            ch = ALIASES[key]
            channels.add(ch)
            matched_aliases.append(key)
            text = text.replace(key, "") # Prevent double counting

    final_cmds = []
    if channels:
        for ch in channels:
            # Route to independent commands
            if is_off:
                final_cmds.append(200 + ch) # e.g., 201 for Off
            else:
                final_cmds.append(100 + ch) # e.g., 101 for On
    elif is_off:
        return [0], None, ["off"]
    else:
        return [], None, []

    duration = None
    dmatch = DURATION_RE.search(raw_text.lower())
    if dmatch:
        value = int(dmatch.group(1))
        unit = dmatch.group(2)
        duration = value * 60 if unit.startswith("min") else value

    return final_cmds, duration, matched_aliases


# ------------------------------------------------------------------
# MediaPipe Hand-Tracking Loop (Keeps EXCLUSIVE 1-to-1 functionality)
# ------------------------------------------------------------------
_vision_enabled = threading.Event()
_vision_enabled.set()
_vision_last_channel = None
_vision_last_sent_at = 0.0
VISION_MIN_INTERVAL = 0.6


def _count_fingers(hand_landmarks, handedness_label: str) -> int:
    lm = hand_landmarks.landmark
    count = 0
    tip_ids = [8, 12, 16, 20]
    pip_ids = [6, 10, 14, 18]
    for tip, pip in zip(tip_ids, pip_ids):
        if lm[tip].y < lm[pip].y:
            count += 1
    if handedness_label == "Right":
        if lm[4].x < lm[3].x:
            count += 1
    else:
        if lm[4].x > lm[3].x:
            count += 1
    return count


def vision_worker():
    global _vision_last_channel, _vision_last_sent_at
    try:
        import mediapipe as mp
        mp_hands = mp.solutions.hands
        mp_drawing = mp.solutions.drawing_utils
    except Exception as e:
        _post_status(False, "MediaPipe missing", None)
        return

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        return

    with mp_hands.Hands(model_complexity=0, min_detection_confidence=0.6, min_tracking_confidence=0.5, max_num_hands=1) as hands:
        while _vision_enabled.is_set():
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            frame = cv2.flip(frame, 1)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            results = hands.process(rgb)
            
            if results.multi_hand_landmarks and results.multi_handedness:
                hand_landmarks = results.multi_hand_landmarks[0]
                label = results.multi_handedness[0].classification[0].label
                finger_count = _count_fingers(hand_landmarks, label)
                
                mp_drawing.draw_landmarks(frame, hand_landmarks, mp_hands.HAND_CONNECTIONS)
                cv2.putText(frame, f"Command Target: Ch {finger_count}", (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
                
                if finger_count in (1, 2, 3, 4):
                    channel = finger_count
                elif finger_count in (0, 5):
                    channel = 0
                else:
                    channel = None

                now = time.time()
                if channel is not None and channel != _vision_last_channel and (now - _vision_last_sent_at) >= VISION_MIN_INTERVAL:
                    send_channel(channel)
                    _vision_last_channel = channel
                    _vision_last_sent_at = now
            
            cv2.imshow("AI Hand Gesture Tracking", frame)
            if cv2.waitKey(1) & 0xFF == 27:
                break
            time.sleep(0.03)
            
    cap.release()
    cv2.destroyAllWindows()


def start_vision_thread():
    t = threading.Thread(target=vision_worker, daemon=True, name="vision-worker")
    t.start()
    return t


# ------------------------------------------------------------------
# Flask Application Service Endpoints
# ------------------------------------------------------------------
@app.route("/")
def index():
    return render_template_string(HTML_PAGE, channel_labels=CHANNEL_LABELS)


@app.route("/api/command", methods=["POST"])
def api_command():
    data = request.get_json(silent=True) or {}
    try:
        channel = int(data.get("channel"))
    except (TypeError, ValueError):
        return jsonify({"accepted": False, "error": "Invalid datatype"}), 400
    
    valid_cmds = [0, 1, 2, 3, 4, 5, 99] + list(range(101, 105)) + list(range(201, 205)) + list(range(301, 305))
    if channel not in valid_cmds:
        return jsonify({"accepted": False, "error": "Index bounds failure"}), 400
    
    normalized = 0 if channel == 5 else channel
    send_channel(normalized)
    return jsonify({"accepted": True, "channel": normalized})


@app.route("/voice-command", methods=["POST"])
def voice_command():
    data = request.get_json(silent=True) or {}
    raw_text = (data.get("text") or "").strip()
    if not raw_text:
        return jsonify({"accepted": False, "error": "Empty command string input"}), 400
    
    cmds, duration, matched = parse_voice_command(raw_text)
    
    if not cmds:
        return jsonify({"accepted": False, "error": "Alias mismatch", "heard": raw_text}), 200
    
    scheduled = False
    for cmd in cmds:
        send_channel(cmd)
        if duration and cmd != 0 and cmd != 99:
            # Map the ON command to its corresponding OFF command for the timer
            off_cmd = 200 + (cmd - 100) if cmd > 100 else 0
            if off_cmd != 0:
                schedule_auto_off(off_cmd, duration)
                scheduled = True
        time.sleep(0.15) # Small delay to prevent ESP32 network overload

    return jsonify({
        "accepted": True,
        "heard": raw_text,
        "matched_alias": ", ".join(matched) if matched else "none",
        "channel": cmds[0] if len(cmds) == 1 else "multiple",
        "label": "Multiple Targets" if len(cmds) > 1 else CHANNEL_LABELS.get(cmds[0]%100, str(cmds[0])),
        "auto_off_in_seconds": duration if scheduled else None,
    })


@app.route("/api/status")
def api_status():
    with _status_lock:
        return jsonify(_last_status)


# ------------------------------------------------------------------
# EMBEDDED DYNAMIC CONTROLLER HTML DOCUMENT
# ------------------------------------------------------------------
HTML_PAGE = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Smart Home Hub Console</title>
<style>
  :root{
    --bg:#0f1115; --panel:#171a21; --accent:#4fd1c5; --accent-dim:#2c8f86;
    --text:#e7e9ee; --muted:#8a8f9c; --danger:#ef5b5b; --radius:14px;
  }
  *{box-sizing:border-box;}
  html,body{margin:0; padding:0; background:var(--bg); color:var(--text);
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;}
  .app{max-width:960px; margin:0 auto; padding:env(safe-area-inset-top) 16px env(safe-area-inset-bottom) 16px;
    min-height:100vh; display:flex; flex-direction:column; gap:16px;}
  header{ padding-top:20px; display:flex; align-items:center; justify-content:space-between; }
  header h1{ font-size:1.15rem; margin:0; letter-spacing:.02em; }
  #status-dot{width:10px; height:10px; border-radius:50%; background:var(--danger);
    display:inline-block; margin-right:8px; transition:background .2s ease;}
  #status-dot.ok{ background:var(--accent); }
  .status-row{ display:flex; align-items:center; font-size:.8rem; color:var(--muted); }

  .command-grid{display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:12px;}
  .cmd-btn{background:var(--panel); border:1px solid #262a33; color:var(--text); border-radius:var(--radius);
    padding:18px 12px; font-size:1rem; display:flex; flex-direction:column; align-items:center; gap:8px;
    cursor:pointer; transition:transform .08s ease, border-color .15s ease; user-select:none;}
  .cmd-btn:active{ transform:scale(.96); border-color:var(--accent); }
  .cmd-btn .icon{ font-size:1.6rem; }

  .voice-panel{background:var(--panel); border-radius:var(--radius); padding:18px;
    display:flex; flex-direction:column; gap:12px; align-items:center;}
  #mic-btn{width:84px; height:84px; border-radius:50%; border:none; background:var(--accent-dim);
    color:#04211d; font-size:2rem; display:flex; align-items:center; justify-content:center;
    cursor:pointer; transition:background .15s ease, transform .1s ease;}
  #mic-btn.listening{ background:var(--danger); transform:scale(1.05); }
  #voice-transcript{min-height:1.4em; text-align:center; color:var(--muted); font-size:.9rem; word-break:break-word;}
  #log{background:var(--panel); border-radius:var(--radius); padding:12px 14px; font-size:.78rem; color:var(--muted);
    max-height:160px; overflow-y:auto; font-family:ui-monospace, SFMono-Regular, Menlo, monospace;}
  #log div{ padding:2px 0; border-bottom:1px solid #20242c; }

  @media (max-width:420px){ .command-grid{ grid-template-columns:repeat(2, 1fr); } }
</style>
</head>
<body>
<div class="app">
  <header>
    <h1>Smart Home Hub Console</h1>
    <div class="status-row"><span id="status-dot"></span><span id="status-text">connecting…</span></div>
  </header>

  <section class="command-grid" id="command-grid">
    <!-- Web Buttons updated to 300 series for 'Independent Toggle' -->
    <button class="cmd-btn" data-ch="301"><span class="icon">💡</span>Bedroom Light</button>
    <button class="cmd-btn" data-ch="302"><span class="icon">🌀</span>Fan</button>
    <button class="cmd-btn" data-ch="303"><span class="icon">🔆</span>Hall Light</button>
    <button class="cmd-btn" data-ch="304"><span class="icon">📺</span>TV</button>
    <button class="cmd-btn" data-ch="0"><span class="icon">⏻</span>All Off</button> 
  </section>

  <section class="voice-panel">
    <button id="mic-btn" type="button" aria-label="Toggle voice command">🎙️</button>
    <div id="voice-transcript">Tap mic and command device parameters...</div>
  </section>
  <section id="log"><div>Console Engine Core Stream Active.</div></section>
</div>

<script>
(function () {
  "use strict";
  const logEl = document.getElementById("log");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");

  function log(msg) {
    const line = document.createElement("div");
    line.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
    logEl.prepend(line);
    while (logEl.children.length > 40) logEl.removeChild(logEl.lastChild);
  }

  function sendChannel(channel) {
    log(`→ channel command ${channel}`);
    fetch("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel })
    })
      .then((r) => r.json())
      .then((data) => { if (!data.accepted) log(`✗ rejected: ${data.error}`); })
      .catch((err) => log(`✗ error: ${err.message}`));
  }

  document.getElementById("command-grid").addEventListener("click", (e) => {
    const btn = e.target.closest(".cmd-btn");
    if (!btn) return;
    sendChannel(parseInt(btn.dataset.ch, 10));
  });

  function pollStatus() {
    fetch("/api/status")
      .then((r) => r.json())
      .then((s) => {
        statusDot.classList.toggle("ok", !!s.ok);
        statusText.textContent = s.detail || (s.ok ? "connected" : "offline");
      })
      .catch(() => {
        statusDot.classList.remove("ok");
        statusText.textContent = "hub unreachable";
      });
  }
  pollStatus();
  setInterval(pollStatus, 4000);

  const micBtn = document.getElementById("mic-btn");
  const transcriptEl = document.getElementById("voice-transcript");
  const SpeechRecognitionImpl = window.SpeechRecognition || window.webkitSpeechRecognition;

  let recognizer = null; let listening = false; let permissionPrimed = false;

  function sendVoiceText(text) {
    fetch("/voice-command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text })
    })
      .then((r) => r.json())
      .then((data) => {
        if (data.accepted) {
          let msg = `✓ heard "${data.heard}" → ${data.label}`;
          if (data.auto_off_in_seconds) msg += ` (auto-off in ${data.auto_off_in_seconds}s)`;
          log(msg);
        } else { log(`✗ voice error: ${data.error}`); }
      })
      .catch((err) => log(`✗ voice network error: ${err.message}`));
  }

  if (!SpeechRecognitionImpl) {
    transcriptEl.textContent = "Speech recognition unsupported."; micBtn.disabled = true;
  } else {
    recognizer = new SpeechRecognitionImpl(); recognizer.lang = "en-US";
    recognizer.interimResults = true;

    recognizer.onstart = () => { listening = true; micBtn.classList.add("listening"); transcriptEl.textContent = "Listening…"; };
    recognizer.onresult = (event) => {
      let finalText = "", interimText = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += chunk; else interimText += chunk;
      }
      transcriptEl.textContent = finalText || interimText || "…";
      if (finalText.trim()) sendVoiceText(finalText.trim());
    };
    recognizer.onend = () => { listening = false; micBtn.classList.remove("listening"); };

    async function primeMicPermission() {
      if (permissionPrimed) return true;
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach((t) => t.stop()); permissionPrimed = true; return true;
      } catch (err) { return false; }
    }
    micBtn.addEventListener("click", async () => {
      if (listening) { recognizer.stop(); return; }
      const granted = await primeMicPermission(); if (!granted) return;
      try { recognizer.start(); } catch (err) {}
    });
  }
})();
</script>
</body>
</html>
"""

def start_tunnel() -> str:
    authtoken = NGROK_DIRECT_TOKEN
    conf.get_default().region = NGROK_REGION
    ngrok.set_auth_token(authtoken)

    tunnel = ngrok.connect(LOCAL_PORT, "http")
    public_url = tunnel.public_url

    print("\n" + "=" * 62)
    print(" 🔥 SMART HOME HUB — TUNNEL PIPELINE SECURITY LOCK SUCCESS")
    print("=" * 62)
    print(f" Local Node Access:  http://127.0.0.1:{LOCAL_PORT}")
    print(f" Global Mobile URL:  {public_url}")
    print(f" Targeted Node Base: {ESP32_BASE_URL}")
    print("=" * 62 + "\n")

    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(public_url)
        qr.make()
        print(" Scan this ASCII QR Matrix code to synchronize dynamic layouts directly:")
        qr.print_ascii(invert=True)
        print("=" * 62 + "\n")
    except ImportError:
        pass

    return public_url


if __name__ == "__main__":
    start_vision_thread()
    public_url = start_tunnel()
    try:
        app.run(host="0.0.0.0", port=LOCAL_PORT, threaded=True)
    finally:
        _vision_enabled.clear()
        with _timers_lock:
            for t in _active_timers:
                t.cancel()
        ngrok.disconnect(public_url)
        ngrok.kill()
