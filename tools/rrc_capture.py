#!/usr/bin/env python3
"""
rrc_capture.py - timestamped K3 serial logger + event marker for RemoteRig capture sessions.

Run this on the same Linux laptop that runs tcpdump, so both logs share one clock.

Usage:
  python3 rrc_capture.py /dev/ttyUSB0                  # interactive
  python3 rrc_capture.py /dev/ttyUSB0 --script         # automated test sequence (receive only)
  python3 rrc_capture.py /dev/ttyUSB0 --script --with-tx   # also keys the transmitter

Interactive keyboard input (type a line, press Enter):
  >FA00014025000;   send a K3 command through the serial port (logged as SEND)
  anything else     logged as a NOTE (e.g. "pressing PTT on panel")
  q                 quit

Log lines:  <ISO time with ms>  <RECV|SEND|NOTE>  <text>
Requires: sudo apt install python3-serial
"""
import argparse, datetime, sys, threading, time
import serial

LOG = None
lock = threading.Lock()

def log(kind, text):
    ts = datetime.datetime.now().isoformat(timespec="milliseconds")
    line = f"{ts}  {kind:4}  {text}"
    with lock:
        print(line, flush=True)
        LOG.write(line + "\n"); LOG.flush()

def reader(ser, stop):
    buf = b""
    while not stop.is_set():
        buf += ser.read(256)
        while b";" in buf:
            msg, buf = buf.split(b";", 1)
            log("RECV", msg.decode("ascii", "replace") + ";")

def send(ser, cmd):
    if not cmd.endswith(";"):
        cmd += ";"
    log("SEND", cmd)
    ser.write(cmd.encode("ascii"))

def step(ser, note, cmd=None, wait=5):
    log("NOTE", note)
    if cmd:
        send(ser, cmd)
    time.sleep(wait)

def run_script(ser, with_tx):
    step(ser, "START marker - query state", "IF")
    step(ser, "idle 30 s (keepalives)", wait=30)
    step(ser, "query VFO A / mode", "FA")
    send(ser, "MD")
    time.sleep(3)
    for f in ("FA00014025000", "FA00014025010", "FA00014025020", "FA00014025030"):
        step(ser, "VFO step", f, wait=2)
    step(ser, "band change to 40 m", "BN03")
    step(ser, "band change to 20 m", "BN05")
    step(ser, "mode USB", "MD2")
    step(ser, "mode CW", "MD3")
    if with_tx:
        step(ser, "PTT ON (CAT)", "TX", wait=3)
        step(ser, "PTT OFF (CAT)", "RX")
        step(ser, "CW text via KY", "KY TEST", wait=8)
    log("NOTE", "script done - now do panel actions (paddle, PTT, knobs), noting each one")

def main():
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("port")
    ap.add_argument("--baud", type=int, default=38400)
    ap.add_argument("--log", default=f"serial_{datetime.datetime.now():%Y%m%d_%H%M%S}.log")
    ap.add_argument("--script", action="store_true")
    ap.add_argument("--with-tx", action="store_true")
    a = ap.parse_args()

    LOG = open(a.log, "a")
    ser = serial.Serial(a.port, a.baud, timeout=0.05)
    stop = threading.Event()
    threading.Thread(target=reader, args=(ser, stop), daemon=True).start()
    log("NOTE", f"logging {a.port} @ {a.baud} to {a.log}")

    if a.script:
        run_script(ser, a.with_tx)

    try:
        for line in sys.stdin:
            line = line.strip()
            if line == "q":
                break
            if line.startswith(">"):
                send(ser, line[1:])
            elif line:
                log("NOTE", line)
    except KeyboardInterrupt:
        pass
    stop.set()
    log("NOTE", "stopped")

if __name__ == "__main__":
    main()
