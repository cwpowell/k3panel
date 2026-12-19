#!/usr/bin/env python3
# k3panel - software control for an Elecraft K3 over RemoteRig
# Copyright (C) 2026 NK8O
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
catbridge.py - share the K3's CAT port with external programs (WSJT-X, FreeDV,
and logging software) while k3panel holds the single RemoteRig link.

The bridge is a transparent K3 CAT pipe. External programs connect either to a
virtual serial port (a PTY, which appears as /dev/ttys* on macOS/Linux) or to a
TCP socket, speak native K3 CAT, and their commands are forwarded to the real
radio over the RemoteRig link. Every reply the radio sends is broadcast back to
all connected clients - exactly how a real K3 behaves on a shared serial bus with
auto-info (AI) enabled, which is what WSJT-X, FreeDV and most loggers expect.

Two commands are handled specially: TX; and RX; from a client are routed through
set_ptt() so the RemoteRig box switches transmit audio on/off. That is what lets
digital-mode audio (fed from a virtual sound device) actually reach the air when
WSJT-X or FreeDV keys the radio over CAT.

Several virtual ports can run at once, so (for example) WSJT-X and a logger can
each open their own port and share the one radio.

PTYs are a Unix feature (macOS/Linux). On Windows, use the TCP listener instead
(or a com0com pair pointed at a small TCP<->serial shim).
"""
import os
import errno
import socket
import threading
import time

try:
    import pty
    import tty
    HAVE_PTY = True
except Exception:                       # Windows, or no pty support
    HAVE_PTY = False


def split_cmds(buf):
    """Split a byte buffer into complete ';'-terminated commands; return
    (list_of_cmd_bytes, remainder_bytes)."""
    out = []
    while True:
        i = buf.find(b';')
        if i < 0:
            break
        out.append(buf[:i + 1])
        buf = buf[i + 1:]
    return out, buf


class CatBridge:
    """Forward K3 CAT between external clients and the radio.

    send_cat(cmd_str)   -> forward a CAT command to the radio (k3panel's radio.send)
    set_ptt(bool)       -> key/unkey WITH transmit-audio routing (radio.set_ptt)
    """

    def __init__(self, send_cat, set_ptt, log=print):
        self.send_cat = send_cat
        self.set_ptt = set_ptt
        self.log = log
        self.running = False
        self._ptys = []                 # list of master fds
        self._links = []                # stable symlinks -> the OS-assigned pty names
        self._tcp = None
        self._tcp_clients = []
        self._serials = []              # pyserial ports (for Windows com0com etc.)
        self._lock = threading.Lock()

    # ---------- lifecycle ----------
    def start(self, n_ptys=2, tcp_port=None, bind_host='127.0.0.1', serial_ports=None):
        """Create the virtual ports. Returns a list of human-readable endpoints.
        bind_host is the TCP listener address: '127.0.0.1' (this machine only) or
        '0.0.0.0' (all interfaces — reachable over the LAN / Tailscale).
        serial_ports is a list of serial/COM port names to open with pyserial —
        the Windows path: pair them with com0com and point the client at the other
        end (e.g. open 'COM11' here, WSJT-X opens 'COM10')."""
        self.running = True
        paths = []
        if HAVE_PTY and n_ptys > 0:
            # Stable symlinks live here so the path a client points at never changes,
            # even though the OS hands out a different /dev/ttysNNN each run.
            link_dir = os.path.join(os.path.expanduser('~'), '.k3panel')
            try:
                os.makedirs(link_dir, exist_ok=True)
            except Exception as e:
                link_dir = None
                self.log(f'Could not create link dir: {e}')
            for idx in range(n_ptys):
                try:
                    mfd, sfd = pty.openpty()
                    tty.setraw(mfd)
                    name = os.ttyname(sfd)
                    os.close(sfd)               # we drive the master; the name persists
                    os.set_blocking(mfd, False) # never block the radio thread on a write
                    self._ptys.append(mfd)
                    link = None
                    if link_dir:
                        link = os.path.join(link_dir, f'cat{idx}')
                        try:
                            if os.path.islink(link) or os.path.exists(link):
                                os.unlink(link)
                            os.symlink(name, link)
                            self._links.append(link)
                        except Exception as e:
                            self.log(f'Symlink {link} failed: {e}'); link = None
                    # Report the stable path (clients point here); note the real device.
                    paths.append(f'{link}  (\u2192 {name})' if link else name)
                except Exception as e:
                    self.log(f'Virtual serial port failed: {e}')
            if self._ptys:
                threading.Thread(target=self._pty_loop, daemon=True).start()
        elif n_ptys > 0 and not HAVE_PTY:
            self.log('Virtual serial ports need macOS/Linux; use the TCP port on Windows.')
        if tcp_port:
            try:
                srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                srv.bind((bind_host, int(tcp_port)))
                srv.listen(5)
                self._tcp = srv
                threading.Thread(target=self._tcp_accept, daemon=True).start()
                paths.append(f'TCP {bind_host}:{int(tcp_port)}')
            except Exception as e:
                self.log(f'TCP listener failed: {e}')
        if serial_ports:
            try:
                import serial
            except Exception:
                serial = None
                self.log('Serial/COM bridge needs pyserial (pip install pyserial).')
            if serial:
                for name in serial_ports:
                    name = name.strip()
                    if not name:
                        continue
                    try:
                        ser = serial.Serial(name, 38400, timeout=0.2)
                        self._serials.append(ser)
                        threading.Thread(target=self._serial_reader, args=(ser,),
                                         daemon=True).start()
                        paths.append(f'Serial {name}')
                    except Exception as e:
                        self.log(f'Serial port {name} failed: {e}')
        return paths

    def _serial_reader(self, ser):
        buf = b''
        while self.running:
            try:
                data = ser.read(256)        # blocks up to the timeout, then returns b''
            except Exception:
                break
            if data:
                buf += data
                cmds, buf = split_cmds(buf)
                if cmds:
                    self._dispatch(cmds, ser)
        try:
            ser.close()
        except Exception:
            pass

    def stop(self):
        self.running = False
        for mfd in self._ptys:
            try:
                os.close(mfd)
            except Exception:
                pass
        self._ptys.clear()
        for link in self._links:
            try:
                os.unlink(link)
            except Exception:
                pass
        self._links.clear()
        for ser in self._serials:
            try:
                ser.close()
            except Exception:
                pass
        self._serials.clear()
        if self._tcp:
            try:
                self._tcp.close()
            except Exception:
                pass
            self._tcp = None
        with self._lock:
            for c in self._tcp_clients:
                try:
                    c.close()
                except Exception:
                    pass
            self._tcp_clients.clear()

    # ---------- client -> radio ----------
    def _dispatch(self, cmds, origin):
        for c in cmds:
            s = c.decode('latin1', 'ignore')
            u = (s[:-1] if s.endswith(';') else s).upper()
            if u == 'TX':
                self.set_ptt(True)
            elif u == 'RX':
                self.set_ptt(False)
            elif s:
                self.send_cat(s, origin)       # tagged so the reply comes back here

    def _pty_loop(self):
        import select
        bufs = {fd: b'' for fd in self._ptys}
        while self.running and self._ptys:
            try:
                r, _, _ = select.select(list(self._ptys), [], [], 0.5)
            except Exception:
                break
            for fd in r:
                try:
                    data = os.read(fd, 4096)
                except OSError as e:
                    if e.errno in (errno.EIO, errno.EBADF):
                        continue           # no client attached yet / closed
                    continue
                if not data:
                    continue
                bufs[fd] = bufs.get(fd, b'') + data
                cmds, bufs[fd] = split_cmds(bufs[fd])
                if cmds:
                    self._dispatch(cmds, fd)

    def _tcp_accept(self):
        while self.running and self._tcp:
            try:
                conn, _ = self._tcp.accept()
            except Exception:
                break
            with self._lock:
                self._tcp_clients.append(conn)
            threading.Thread(target=self._tcp_reader, args=(conn,), daemon=True).start()

    def _tcp_reader(self, conn):
        buf = b''
        while self.running:
            try:
                data = conn.recv(4096)
            except Exception:
                break
            if not data:
                break
            buf += data
            cmds, buf = split_cmds(buf)
            if cmds:
                self._dispatch(cmds, conn)
        with self._lock:
            if conn in self._tcp_clients:
                self._tcp_clients.remove(conn)
        try:
            conn.close()
        except Exception:
            pass

    # ---------- radio -> one client ----------
    def deliver(self, origin, reply):
        """Send a CAT reply back to ONLY the client that asked for it. `origin`
        is the pty master fd (int) or the client socket. Called from the radio
        receive thread; must never block."""
        if not self.running:
            return
        data = reply.encode('latin1', 'ignore')
        if isinstance(origin, int):            # a pty master fd
            if origin in self._ptys:
                try:
                    os.write(origin, data)
                except Exception:
                    pass                       # buffer full / no reader: drop
        elif hasattr(origin, 'sendall'):       # a TCP client socket
            try:
                origin.sendall(data)
            except Exception:
                pass
        else:                                  # a pyserial port
            try:
                origin.write(data)
            except Exception:
                pass

    def status(self):
        with self._lock:
            tcp = len(self._tcp_clients)
        return {'ptys': len(self._ptys), 'tcp_clients': tcp}
