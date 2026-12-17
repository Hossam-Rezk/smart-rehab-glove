# Run on the Pico by setup_pico.bat: joins the Wi-Fi, then tests the cloud relay.
import network
import time
import config
import wifi_config

w = network.WLAN(network.STA_IF)
w.active(True)
w.connect(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)
for _ in range(150):
    if w.isconnected() or w.status() < 0:
        break
    time.sleep_ms(100)
if w.isconnected():
    print("    [OK] Joined", wifi_config.WIFI_SSID, "- glove address", w.ifconfig()[0])
    try:
        from relay import Relay
        r = Relay(config.RELAY_HOST, config.RELAY_KEY, wifi_config.WIFI_PAIR_CODE)
        if r.connect():
            print("    [OK] Cloud relay reached: the website can connect over Wi-Fi.")
        else:
            print("    [!] Joined Wi-Fi but could not reach the cloud relay:", r.error)
            print("        Check that this network has internet access.")
        r.close()
    except Exception as e:
        print("    [!] Cloud relay test failed:", e)
else:
    reasons = {-3: "wrong password", -2: "network not found (the Pico needs 2.4 GHz Wi-Fi)", -1: "connection failed"}
    print("    [!] Could not join", wifi_config.WIFI_SSID, "-", reasons.get(w.status(), "timed out"))
    print("    USB will still work. Run setup_pico.bat again to fix the Wi-Fi settings.")
w.disconnect()
