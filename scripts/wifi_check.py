# Run on the Pico by setup_pico.bat: tries the Wi-Fi settings and prints the result.
import network
import time
import wifi_config

w = network.WLAN(network.STA_IF)
w.active(True)
w.connect(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)
for _ in range(150):
    if w.isconnected() or w.status() < 0:
        break
    time.sleep_ms(100)
if w.isconnected():
    print("    [OK] Joined", wifi_config.WIFI_SSID)
    print("    Glove Wi-Fi address:", w.ifconfig()[0])
else:
    reasons = {-3: "wrong password", -2: "network not found (the Pico needs 2.4 GHz Wi-Fi)", -1: "connection failed"}
    print("    [!] Could not join", wifi_config.WIFI_SSID, "-", reasons.get(w.status(), "timed out"))
    print("    USB will still work. Run setup_pico.bat again to fix the Wi-Fi settings.")
w.disconnect()
