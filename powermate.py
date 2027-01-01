"""
powermate.py -- Griffin PowerMate USB knob reader for k3panel.

A background thread opens the knob and emits Qt signals for rotation and button
edges; the GUI thread decides what they do. It is entirely optional: if no
backend or device is present, available() is False and k3panel is unaffected.
The thread keeps retrying, so the knob can be plugged in after launch.

Two backends, chosen by platform:

  * Windows / macOS: hidapi (pip install hidapi). The knob is a plain HID device
    there, opened directly.

  * Linux: python-evdev (pip install evdev). The Linux kernel's own 'powermate'
    driver claims the device and exposes it as an input-event device (REL_DIAL +
    BTN_0), so there is no raw-HID node for hidapi to open -- we read the kernel
    events instead. Your user needs read access to the event device; see the
    udev rule in the project notes (TAG+="uaccess" for vendor 077d).

Protocol (either way): rotation is a signed delta (negative = counter-clockwise);
the button is up/down. Griffin vendor 0x077D, product 0x0410 (PowerMate USB) or
0x04AA (older soundKnob).
"""
import sys
import threading
import time

_LINUX = sys.platform.startswith('linux')

HAVE_HID = False
HAVE_EVDEV = False
if _LINUX:
    try:
        import evdev
        from evdev import ecodes
        HAVE_EVDEV = True
    except Exception:
        HAVE_EVDEV = False
else:
    try:
        import hid
        HAVE_HID = True
    except Exception:
        HAVE_HID = False

from PyQt6.QtCore import QObject, pyqtSignal

VENDOR = 0x077D
PRODUCTS = (0x0410, 0x04AA)


class PowerMate(QObject):
    rotated = pyqtSignal(int)        # signed detents since last event (+CW / -CCW)
    pressed = pyqtSignal(bool)       # True on button down, False on release
    status = pyqtSignal(str)         # 'connected' | 'waiting' | 'in use' | 'no access' | 'unavailable'

    def __init__(self):
        super().__init__()
        self._run = False
        self._thr = None
        self._found = False

    def available(self):
        return HAVE_HID or HAVE_EVDEV

    def backend(self):
        return 'evdev' if HAVE_EVDEV else 'hidapi' if HAVE_HID else 'none'

    def start(self):
        if self._run:
            return
        if not self.available():
            self.status.emit('unavailable')
            return
        self._run = True
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._thr.start()

    def stop(self):
        self._run = False
        t = self._thr
        if t is not None and t.is_alive():
            t.join(timeout=0.6)
        self._thr = None

    # ---- dispatch ----
    def _loop(self):
        if HAVE_EVDEV:
            self._loop_evdev()
        elif HAVE_HID:
            self._loop_hid()

    # ---- hidapi backend (Windows / macOS) ----
    def _open_hid(self):
        self._found = False
        try:
            devs = hid.enumerate(VENDOR, 0)
        except Exception:
            return None
        target = next((d for d in devs if d.get('product_id') in PRODUCTS), None)
        if target is None and devs:
            target = devs[0]
        if target is None:
            return None
        self._found = True                         # it is there; if it won't open, another program has it
        try:
            dev = hid.device()
            if target.get('path'):
                dev.open_path(target['path'])
            else:
                dev.open(target['vendor_id'], target['product_id'])
            dev.set_nonblocking(False)
            return dev
        except Exception:
            return None

    def _loop_hid(self):
        dev = None
        last_btn = 0
        said = None
        while self._run:
            if dev is None:
                dev = self._open_hid()
                if dev is None:
                    state = 'in use' if self._found else 'waiting'
                    if state != said:
                        self.status.emit(state); said = state
                    time.sleep(1.5)
                    continue
                last_btn = 0; said = None
                self.status.emit('connected')
            try:
                data = dev.read(8, timeout_ms=200)
            except Exception:
                try:
                    dev.close()
                except Exception:
                    pass
                dev = None
                continue
            if not data:
                continue
            btn = data[0] & 0x01
            if btn != last_btn:
                last_btn = btn
                self.pressed.emit(bool(btn))
            if len(data) > 1 and data[1]:
                d = data[1] - 256 if data[1] > 127 else data[1]
                if d:
                    self.rotated.emit(d)
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass

    # ---- evdev backend (Linux) ----
    def _find_evdev(self):
        try:
            paths = evdev.list_devices()
        except Exception:
            return None
        best = None
        for path in paths:
            try:
                d = evdev.InputDevice(path)
            except PermissionError:
                return 'denied'
            except Exception:
                continue
            name = (d.name or '').lower()
            rel = d.capabilities().get(ecodes.EV_REL, [])
            vid_ok = getattr(d.info, 'vendor', 0) == VENDOR
            if 'powermate' in name or 'griffin' in name or vid_ok or ecodes.REL_DIAL in rel:
                best = d
                break
            d.close()
        return best

    def _loop_evdev(self):
        import select
        dev = None
        waiting = False
        while self._run:
            if dev is None:
                found = self._find_evdev()
                if found == 'denied':
                    self.status.emit('no access')
                    time.sleep(2.0)
                    continue
                if found is None:
                    if not waiting:
                        self.status.emit('waiting'); waiting = True
                    time.sleep(1.5)
                    continue
                dev = found; waiting = False
                self.status.emit('connected')
            try:
                r, _, _ = select.select([dev.fd], [], [], 0.2)
                if not r:
                    continue
                for ev in dev.read():
                    if ev.type == ecodes.EV_REL and ev.code == ecodes.REL_DIAL:
                        if ev.value:
                            self.rotated.emit(int(ev.value))
                    elif ev.type == ecodes.EV_KEY and ev.code == ecodes.BTN_0:
                        if ev.value in (0, 1):     # ignore key-repeat (2)
                            self.pressed.emit(bool(ev.value))
            except (OSError, Exception):
                try:
                    dev.close()
                except Exception:
                    pass
                dev = None                          # device went away; re-find
                continue
        if dev is not None:
            try:
                dev.close()
            except Exception:
                pass
