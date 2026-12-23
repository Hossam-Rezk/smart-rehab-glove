# ============================================================
#  PRJ-020 Smart Rehabilitation Glove  -  config.py
#  Settings for the Raspberry Pi Pico 2 W.
#
#  You normally do not need to change anything here.
#  The glove talks to the website through the USB cable and, if
#  you chose a Wi-Fi network on the website, also over Wi-Fi
#  (through the cloud relay below). The network, its password
#  and the pairing code are saved on the Pico in wifi.json.
# ============================================================

DEVICE_ID = "PRJ-020-GLOVE-01"     # name shown on the website

# ------------------------------------------------------------
# Pins  (match the Hardware Wiring Guide)
# ------------------------------------------------------------
FLEX_ADC_PIN = 26                  # flex sensor on the MIDDLE finger: GP26 / ADC0
TOUCH_PIN = 16                     # touch pad on the THUMB (TTP223 OUT): GP16
BUZZER_PIN = 15                    # GP15

# False = buzzer sounds when the pin is HIGH (bare 2-leg buzzer).
# True  = buzzer sounds when the pin is LOW  (many 3-pin buzzer boards).
BUZZER_ACTIVE_LOW = False

RGB_RED_PIN = 13                   # GP13
RGB_GREEN_PIN = 12                 # GP12
RGB_BLUE_PIN = 11                  # GP11
RGB_COMMON_ANODE = False           # True if the long LED leg goes to 3.3 V
RGB_ENABLED = True
RGB_BRIGHTNESS = 50                # 0-100

# ------------------------------------------------------------
# Flex sensor
#   0 % = finger straight, 100 % = fully bent. The website's
#   "Calibrate" step measures both positions and saves them on
#   the glove (calib.json), whichever way the divider is wired.
# ------------------------------------------------------------
FLEX_RAW_FLAT = 5300               # used only until the first calibration
FLEX_RAW_BENT = 11800              # (measured on this glove: the reading RISES when bent)
FLEX_MIN_SPAN = 1500               # straight and bent must differ by at least this
FLEX_SMOOTHING_MS = 30             # low-pass time constant (light smoothing)
# Keep both margins the same as in web/src/calibration.js.
FLEX_FLAT_MARGIN = 8               # % of the range that still counts as straight
FLEX_BENT_MARGIN = 20              # higher = less bending needed to reach 100 %

# ------------------------------------------------------------
# Touch pad
# ------------------------------------------------------------
TOUCH_DEBOUNCE_MS = 8              # the pad must be stable this long to count

# ------------------------------------------------------------
# Exercise feedback (the website can change the target)
# ------------------------------------------------------------
BEND_TARGET_PERCENT = 60           # double beep when reached
BEND_RELEASE_PERCENT = 30          # must drop below this to re-arm
BEEP_ON_TOUCH = True
BEEP_ON_TARGET = True
FLASH_ON_TOUCH = True

# ------------------------------------------------------------
# Timing
# ------------------------------------------------------------
SAMPLE_INTERVAL_MS = 10            # 100 readings per second
RELAY_BATCH_MS = 50                # Wi-Fi: send a batch every 50 ms during an exercise
RELAY_IDLE_BATCH_MS = 200          # ... and every 200 ms otherwise (saves the cloud quota)

# ------------------------------------------------------------
# Wi-Fi cloud relay (Supabase Realtime). Only used once a
# network was chosen on the website. These are PUBLIC values
# (the same "publishable" key the website uses), not secrets.
# ------------------------------------------------------------
WIFI_HOSTNAME = "rehab-glove"
RELAY_HOST = "xknunhydfjipeaqiwsuk.supabase.co"
RELAY_KEY = "sb_publishable_J7ixTYaonm4gLp4wtNeFjA_AfcOYqqF"
