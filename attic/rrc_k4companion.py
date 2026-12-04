#!/usr/bin/env python3
"""
rrc_k4companion.py - launch K4-Companion driving a K3 over RemoteRig.

This wraps the unmodified K4-Companion script: it imports it as a module (the
`if __name__=='__main__'` guard stops it auto-running), subclasses its Server
class as RrcServer to carry CAT over the RemoteRig link (via rrclink.py) instead
of the K4's TCP protocol, rebinds the module's Server name to the subclass so the
app builds our backend, and then runs the app's main().

ITERATION 1 SCOPE: control plane only. Goal = the real K4-Companion window opens
and shows/drives the K3's frequency and mode over RRC. Audio and real-time keying
are stubbed here on purpose, so this first run isolates "does the app come up
wrapped and talk to the radio" from the audio engine. Those are the next steps.

USAGE:
  python3 rrc_k4companion.py /path/to/k4companion.py
  K4C_PATH=/path/to/k4companion.py python3 rrc_k4companion.py

Set the radio's IP address and SIP password in K4-Companion's own Server settings
tab (Address = the radio-side RRC IP, e.g. 203.0.113.10; Password = your SIP
password). rrclink.py and rrc_backend.py must be in the same folder as this file.

Keep the RemoteRig control box OFF while using this (the radio box accepts one
connection). If the app can't find its config file, pass K4-Companion's usual
config options after the script path - they are forwarded to it unchanged.
"""
import os
import sys
import importlib.util
import queue
import threading


def load_k4companion(path):
    """Import the K4-Companion script (any filename, with or without a .py
    extension) as a module, without running its main()."""
    from importlib.machinery import SourceFileLoader
    path = os.path.abspath(path)
    loader = SourceFileLoader('k4companion', path)   # force Python-source loading
    spec = importlib.util.spec_from_loader('k4companion', loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['k4companion'] = mod
    loader.exec_module(mod)
    return mod


def make_rrc_server_class(k4):
    """Define RrcServer as a subclass of the app's Server, overriding only the
    transport. Everything else (command dispatch, subscriptions, settings, the
    UI's view of the server) is inherited unchanged."""
    from rrclink import RrcLink

    Server = k4.Server

    class RrcServer(Server):
        # ---- construction ----
        def __init__(self):
            super().__init__()               # runs the app's own Server setup
            self.type = 'k3'                 # the app branches on server.type
            self.link = None
            # Audio.get_singleton() reads this; give it a real queue so the
            # app's audio layer doesn't choke even though we don't fill it yet.
            if self.k4_raw_rx_audio_queue is None:
                self.k4_raw_rx_audio_queue = queue.Queue(self.k4_raw_rx_audio_queue_size)

        # ---- settings edits: store values WITHOUT the K4's restart-on-change ----
        # The K4 Server restarts the whole app (and auto-reconnects) whenever the
        # address/password changes. For the RRC link that means trying to connect
        # with a half-typed address, and it binds UDP ports that a restart would
        # collide with. So we just store the values here and connect only when
        # the user explicitly connects.
        def set_address(self, address_port):
            address, port = self.split_address_port(address_port)
            if address != '':
                self.address = address
            if port != '':
                self.port = int(port)
            self.address_port = address_port

        def set_proxy(self, proxy_address_port):
            self.proxy_address_port = proxy_address_port   # proxy unused by RRC

        def set_new_password(self, password):
            self.password = password
            self.__class__.password = password

        # ---- connection over RRC (replaces the K4 TCP/TLS connect) ----
        def connect(self):
            if self.connected:
                return True
            # tear down any link from a previous attempt (frees the UDP ports)
            if self.link is not None:
                try:
                    self.link.close()
                except Exception:
                    pass
                self.link = None
            self.password = self.password_from_settings()
            host = (self.address or '').strip()
            if not host:
                k4.Popup.error("No radio address. Set it in the Server tab "
                               "(the radio-side RRC IP), then connect.")
                return False
            if self.password in (None, ''):
                k4.Popup.error("No SIP password. Set it in the Server tab, then connect.")
                return False
            # RRC ports. Enter "ip:sipport" in the Address field to override the
            # default; audio and command ports follow as sip+1 and sip+2 (true
            # for both the RemoteRig default 13000-13002 and schemes like
            # 45025-45027). self.port is the K4 default (9204) when unset, which
            # we treat as "use the RRC default 45025". A later phase adds three
            # explicit port fields for non-contiguous setups.
            sip = self.port if (self.port and self.port != 9204) else 45025
            ports = (sip, sip + 1, sip + 2)
            try:
                link = RrcLink(host, self.password, ports=ports, log=k4.vprint1)
            except Exception as e:
                k4.Popup.error(f"Could not reach '{host}' on ports {ports}: {e}")
                return False
            self.link = link
            self.link.on_cat = self._rrc_on_cat
            self.link.on_rx_audio = self._rrc_on_audio
            self.link.on_state = self._rrc_on_state
            self.received_cat_cmd = False
            self.printed_connection_warning = False
            try:
                self.link.start()
            except Exception as e:
                k4.Popup.error(f"RRC link failed to start: {e}")
                self.link = None
                return False
            return True

        def _rrc_on_state(self, state, info=''):
            if state == 'connected':
                self.connected = True
                self.printed_connection_warning = False
                self.send_str('AI2;')        # auto-info: K3 echoes changes -> UI stays in sync
                for cb in self.connect_callbacks:
                    try:
                        cb()
                    except Exception as e:
                        k4.vprint1(f'connect callback error: {e}')
                self._rrc_request_initial()
            elif state == 'closed':
                self.connected = False

        def _rrc_on_cat(self, reply):
            """A K3 CAT reply arrived (channel 03). Feed it into the app's own
            dispatch, which updates parameters and notifies UI subscribers."""
            r = reply[:-1] if reply.endswith(';') else reply
            if not r:
                return
            self.received_cat_cmd = True
            try:
                self.receive_k4_responses([r])
            except Exception as e:
                k4.vprint1(f'dispatch error for {r!r}: {e}')

        INITIAL_QUERIES = ('FA;', 'FB;', 'MD;', 'MD$;', 'FW;', 'FW$;',
                           'RT;', 'XT;', 'PC;', 'KS;', 'TM;', 'BN;', 'IF;')

        def _rrc_request_initial(self):
            # Wait for the K3 to wake (it sends PS1;/ID017; on its own), then
            # query the UI's startup state, retrying only the stragglers.
            def poll():
                for _ in range(100):
                    if not self.connected:
                        return
                    if self.k4_parameters:
                        break
                    threading.Event().wait(0.1)
                for _ in range(6):
                    if not self.connected:
                        return
                    pending = [q for q in self.INITIAL_QUERIES
                               if k4.cmd_base(q) not in self.k4_parameters]
                    if not pending:
                        return
                    for q in pending:
                        self.send_str(q)
                    threading.Event().wait(1.5)
            threading.Thread(target=poll, name='rrc-initial', daemon=True).start()

        # ---- CAT send (replaces the K4 packet framing) ----
        def send_str(self, cmd, force_as_string=False):
            if not (self.link and self.connected):
                return
            c = cmd if cmd.endswith(';') else cmd + ';'
            u = c[:-1].upper()
            if k4.Options.debug >= 1:        # show what the UI sends, under -d
                k4.vprint1(f'{self.name}: sent: {c}')
            if u == 'TX':                    # key: route mic audio + CAT key
                self.link.set_ptt(True)
            elif u == 'RX':
                self.link.set_ptt(False)
            else:
                self.link.send_cat(c)

        # ---- audio: stubbed in iteration 1 (silent) ----
        def send_audio_packet(self, audio_bytes, encode_mode=None, frame_size=0):
            pass                             # TODO iteration 2: self.link.push_mic(...)

        def _rrc_on_audio(self, seq, pcm):
            pass                             # TODO iteration 2: play received audio

        # ---- panadapter: none over RRC ----
        def received_pan(self, data):        pass
        def received_minipan(self, data):    pass

        # ---- teardown: drop the RRC link cleanly, never power off the radio ----
        def close(self):
            # super().close() does the safe cleanup (MIDI/serial/keyer) and, for
            # a non-k4 server, skips the K4 socket teardown. We deliberately do
            # NOT send exit_cmds here: on the K3 those could be a power-off
            # (PS0;), and exiting the app must not shut down the remote radio.
            try:
                super().close()
            finally:
                if self.link:
                    try:
                        self.link.close()     # sends SIP BYE; leaves the radio on
                    except Exception:
                        pass
                    self.link = None
                self.connected = False

        def exit(self):
            # The base exit() sends PING; (a K4 command the K3 doesn't know).
            # Just close the link instead.
            self.close()

    return RrcServer


def main():
    args = sys.argv[1:]
    k4c_path = os.environ.get('K4C_PATH')
    if args and not args[0].startswith('-'):
        k4c_path = args.pop(0)
    if not k4c_path:
        print('usage: python3 rrc_k4companion.py /path/to/k4companion.py')
        print('   or: K4C_PATH=/path/to/k4companion.py python3 rrc_k4companion.py')
        return
    if not os.path.isfile(k4c_path):
        print(f'K4-Companion script not found: {k4c_path}')
        return

    # make rrclink.py / rrc_backend.py importable from this file's folder
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    # forward any remaining args to K4-Companion's own option parser
    sys.argv = [k4c_path] + args

    k4 = load_k4companion(k4c_path)
    RrcServer = make_rrc_server_class(k4)
    k4.Server = RrcServer                    # start()'s `Server()` now builds ours
    print('Launching K4-Companion with the K3/RemoteRig backend (iteration 1: '
          'control plane, audio stubbed)...')
    k4.main()


if __name__ == '__main__':
    main()
