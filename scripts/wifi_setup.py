"""Asks for the Wi-Fi network the glove should join (optional).

Writes pico/wifi_config.py (kept on this PC only, never committed).
Exit code: 0 = Wi-Fi settings ready, 2 = no Wi-Fi (USB only).
"""
import os
import sys

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pico", "wifi_config.py")


def read_current():
    values = {}
    try:
        with open(PATH, encoding="utf-8") as f:
            exec(f.read(), values)
    except (OSError, SyntaxError):
        return None
    return values.get("WIFI_SSID") or None


def main():
    print()
    print("  Wi-Fi (optional): the glove can also connect without the USB cable.")
    print("  The PC and the glove must be on the same Wi-Fi network (2.4 GHz).")
    current = read_current()
    if current:
        print("  Current Wi-Fi network: " + current)
        answer = input("  Press Enter to keep it, type a new network name, or type - for USB only: ").strip()
        if answer == "":
            return 0
    else:
        answer = input("  Wi-Fi network name (press Enter to skip and use USB only): ").strip()
    if answer in ("", "-"):
        try:
            os.remove(PATH)
        except OSError:
            pass
        return 2
    password = input("  Wi-Fi password for \"{}\": ".format(answer))
    with open(PATH, "w", encoding="utf-8") as f:
        f.write("# Created by setup_pico.bat - the Wi-Fi network the glove joins.\n")
        f.write("WIFI_SSID = {!r}\n".format(answer))
        f.write("WIFI_PASSWORD = {!r}\n".format(password))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(2)
