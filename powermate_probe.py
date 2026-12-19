#!/usr/bin/env python3
"""
powermate_probe.py  --  confirm the Griffin PowerMate is reachable and watch its
events, before/while wiring it into k3panel.

Windows / macOS (HID):   python3 -m pip install --user hidapi
Linux (kernel evdev):    python3 -m pip install --user evdev

Run:   python3 powermate_probe.py

Turn the knob both ways and press it. Rotation should go + one way and - the
other; the button should read 1 while pressed. Ctrl-C to quit.

On Linux the kernel's own 'powermate' driver claims the knob and presents it as
an input-event device (REL_DIAL + BTN_0), so we read evdev there -- hidapi can't
see it. If you get a permission error, add this udev rule and replug:

  echo 'SUBSYSTEM=="input", ATTRS{idVendor}=="077d", TAG+="uaccess"' | \\
      sudo tee /etc/udev/rules.d/99-powermate.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
"""
import sys
import time

VENDOR = 0x077D
PRODUCTS = (0x0410, 0x04AA)


def probe_linux_evdev():
    try:
        import evdev
        from evdev import ecodes
    except Exception as e:
        print("Could not import 'evdev':", e)
        print("Install it with:  python3 -m pip install --user evdev")
        return 1
    try:
        paths = evdev.list_devices()
    except Exception as e:
        print("Could not list input devices:", e); return 2
    dev = None
    for p in paths:
        try:
            d = evdev.InputDevice(p)
        except PermissionError:
            print(f"Permission denied opening {p}. Add the udev rule (see top of "
                  f"this file) and replug, or run once with sudo to test.")
            return 3
        except Exception:
            continue
        name = (d.name or '').lower()
        rel = d.capabilities().get(ecodes.EV_REL, [])
        vid = getattr(d.info, 'vendor', 0)
        print(f"  {p}  name={d.name!r}  vendor=0x{vid:04x}  REL_DIAL={ecodes.REL_DIAL in rel}")
        if 'powermate' in name or 'griffin' in name or vid == VENDOR or ecodes.REL_DIAL in rel:
            dev = d; break
        d.close()
    if dev is None:
        print("No PowerMate-like input device found. Is it plugged in?")
        return 4
    print(f"\nReading {dev.path} ({dev.name!r}). Turn and press the knob; Ctrl-C to quit.\n")
    try:
        for ev in dev.read_loop():
            if ev.type == ecodes.EV_REL and ev.code == ecodes.REL_DIAL:
                print(f"rotate  delta={ev.value:+d}")
            elif ev.type == ecodes.EV_KEY and ev.code == ecodes.BTN_0:
                print(f"button  {'down' if ev.value else 'up'}")
    except KeyboardInterrupt:
        pass
    finally:
        dev.close()
        print("\nClosed.")
    return 0


def probe_hid():
    try:
        import hid
    except Exception as e:
        print("Could not import 'hid':", e)
        print("Install it with:  python3 -m pip install --user hidapi")
        return 1
    found = list(hid.enumerate(VENDOR, 0))
    if not found:
        print("No Griffin (0x077D) HID device found. Plugged in? Another app holding it?")
        return 2
    print("Griffin HID devices visible:")
    for d in found:
        print(f"  vid=0x{d['vendor_id']:04x} pid=0x{d['product_id']:04x} "
              f"product={d.get('product_string')!r} path={d.get('path')}")
    target = next((d for d in found if d['product_id'] in PRODUCTS), found[0])
    dev = hid.device()
    try:
        if target.get('path'):
            dev.open_path(target['path'])
        else:
            dev.open(target['vendor_id'], target['product_id'])
    except Exception as e:
        print("\nFailed to open the device:", e)
        return 3
    print(f"\nOpened 0x{target['vendor_id']:04x}:0x{target['product_id']:04x} "
          f"({target.get('product_string')!r}). Turn and press the knob; Ctrl-C to quit.\n")
    dev.set_nonblocking(False)
    try:
        while True:
            data = dev.read(8, timeout_ms=1000)
            if not data:
                continue
            button = data[0] & 0x01
            delta = data[1] - 256 if data[1] > 127 else data[1]
            print(f"button={button}  delta={delta:+d}   raw={[f'{b:02x}' for b in data]}")
    except KeyboardInterrupt:
        pass
    finally:
        dev.close()
        print("\nClosed.")
    return 0


if __name__ == '__main__':
    if sys.platform.startswith('linux'):
        print("Linux: reading the kernel evdev device (REL_DIAL / BTN_0).\n")
        sys.exit(probe_linux_evdev())
    else:
        sys.exit(probe_hid())
