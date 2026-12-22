#!/usr/bin/env python3
"""
shuttle_probe.py -- confirm a Contour ShuttleXpress is reachable and watch its
report bytes, to verify the decode k3panel uses.

Setup:  python3 -m pip install hidapi
Run:    python3 shuttle_probe.py

Turn the jog wheel (inner), sweep the shuttle ring (outer, spring-return), and
press each of the five buttons in turn. Note which physical button lights up which
index -- that's what we'll map. Ctrl-C to quit.

Expected 5-byte report: [0]=shuttle -7..+7, [1]=jog wrapping 0..255,
[3],[4]=buttons via (b3>>4)|((b4&1)<<4). If your unit differs, paste the raw= line.
"""
import sys

VENDOR = 0x0B33
PRODUCT = 0x0020

try:
    import hid
except Exception as e:
    print("Could not import 'hid':", e)
    print("Install it with:  python3 -m pip install hidapi")
    sys.exit(1)

found = list(hid.enumerate(VENDOR, 0))
if not found:
    print("No Contour (0x0B33) device found. Is the ShuttleXpress plugged in?")
    sys.exit(2)

print("Contour devices visible:")
for d in found:
    print(f"  vid=0x{d['vendor_id']:04x} pid=0x{d['product_id']:04x} "
          f"product={d.get('product_string')!r} path={d.get('path')}")

target = next((d for d in found if d['product_id'] == PRODUCT), found[0])
dev = hid.device()
try:
    if target.get('path'):
        dev.open_path(target['path'])
    else:
        dev.open(target['vendor_id'], target['product_id'])
except Exception as e:
    print("\nFailed to open the device:", e)
    sys.exit(3)

print(f"\nOpened 0x{target['vendor_id']:04x}:0x{target['product_id']:04x} "
      f"({target.get('product_string')!r}). Jog / shuttle / press buttons; Ctrl-C to quit.\n")

dev.set_nonblocking(False)
last_jog = None
try:
    while True:
        data = dev.read(8, timeout_ms=1000)
        if not data or len(data) < 5:
            continue
        shuttle = data[0] - 256 if data[0] > 127 else data[0]
        jog = data[1]
        jog_d = '' if last_jog is None else f'{((jog-last_jog+128)%256-128):+d}'
        last_jog = jog
        btns = (data[3] >> 4) | ((data[4] & 0x01) << 4)
        pressed = [str(i + 1) for i in range(5) if (btns >> i) & 1] or ['-']
        print(f"shuttle={shuttle:+d}  jog={jog:3d} (d{jog_d})  buttons={' '.join(pressed)}"
              f"   raw={[f'{b:02x}' for b in data]}")
except KeyboardInterrupt:
    pass
finally:
    dev.close()
    print("\nClosed.")
