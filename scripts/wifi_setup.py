"""Asks for the Wi-Fi network the glove should join (optional).

Writes pico/wifi_config.py (kept on this PC only, never committed) with the
network name, password and the glove's PAIRING CODE. The website uses the
pairing code to find this glove over Wi-Fi (through the cloud relay).
Exit code: 0 = Wi-Fi settings ready, 2 = no Wi-Fi (USB only).
"""
import os
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "pico", "wifi_config.py")
CONFIG = os.path.join(ROOT, "pico", "config.py")
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I mix-ups


def read_current():
    values = {}
    try:
        with open(PATH, encoding="utf-8") as f:
            exec(f.read(), values)
    except (OSError, SyntaxError):
        return {}
    return values


def relay_configured():
    values = {}
    with open(CONFIG, encoding="utf-8") as f:
        exec(f.read(), values)
    return "YOUR-" not in values.get("RELAY_HOST", "YOUR-") + values.get("RELAY_KEY", "YOUR-")


def new_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def show_code(code):
    print()
    print("  +--------------------------------------------+")
    print("  |  Glove pairing code:  {}-{}            |".format(code[:4], code[4:]))
    print("  |  Type it on the website under \"Wi-Fi\".     |")
    print("  +--------------------------------------------+")


def write(ssid, password, code):
    with open(PATH, "w", encoding="utf-8") as f:
        f.write("# Created by setup_pico.bat - the Wi-Fi network the glove joins.\n")
        f.write("WIFI_SSID = {!r}\n".format(ssid))
        f.write("WIFI_PASSWORD = {!r}\n".format(password))
        f.write("# The website finds this glove with this code. Keep it private.\n")
        f.write("WIFI_PAIR_CODE = {!r}\n".format(code))


def main():
    print()
    print("  Wi-Fi (optional): the glove can also connect without the USB cable,")
    print("  from any network, through the internet. The glove needs 2.4 GHz Wi-Fi.")
    if not relay_configured():
        print("  [!] The cloud relay is not set in pico/config.py (RELAY_HOST / RELAY_KEY).")
        print("      Wi-Fi will not work until it is. Using USB only for now.")
        return 2
    current = read_current()
    code = current.get("WIFI_PAIR_CODE") or new_code()
    if current.get("WIFI_SSID"):
        print("  Current Wi-Fi network: " + current["WIFI_SSID"])
        answer = input("  Press Enter to keep it, type a new network name, or type - for USB only: ").strip()
        if answer == "":
            write(current["WIFI_SSID"], current.get("WIFI_PASSWORD", ""), code)
            show_code(code)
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
    write(answer, password, code)
    show_code(code)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(2)
