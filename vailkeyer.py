"""
vailkeyer.py - MIDI keying input for k3panel, with first-class support for the
Vail adapter (and Vail Audio Adapter), plus generic MIDI keyers.

Model (matches what RemoteRig does, not what the K4 does): the keyer device
produces clean key-down/up edges and k3panel forwards each edge to the radio over
RemoteRig channel 05 (see rrclink.cw_key). The Vail adapter runs its *own* keyer
in hardware, so the edges are rock-steady and it makes its own zero-latency
sidetone; k3panel just forwards and mutes the K3's (laggy) remote monitor.

- Vail adapter in a keyer mode: it keys itself and sends the keyed output as MIDI
  notes (notes 0/1/2 all count as "key"). We treat any note-on as key-down and
  any note-off as key-up.
- Generic MIDI keyer: same - note-on = down, note-off = up.
- Passthrough (adapter sends raw paddles for a software keyer) needs an app-side
  iambic keyer, which k3panel does not have yet; it is listed but flagged.

MIDI-out configuration of the Vail adapter mirrors W7DA's K4Companion:
  set MIDI mode, keyer mode, speed, pitch, paddle swap, and (Vail Audio) sidetone.

rtmidi (python-rtmidi) is imported lazily; if it is not installed, HAVE_MIDI is
False and list_input_ports() returns [] so the app still runs.
"""
import math

try:
    import rtmidi
    HAVE_MIDI = True
except Exception:              # pragma: no cover - absence is a valid state
    rtmidi = None
    HAVE_MIDI = False

# The Vail adapter's keyer modes, in the order its firmware numbers them
# (program-change value). Passthrough (0) hands the raw paddles to a software
# keyer; the rest key on the adapter itself.
VAIL_KEYER_MODES = (
    'Passthrough',
    'Straight Key (cootie)',
    'Bug (semi-automatic)',
    'Electric Bug',
    'Single Dot',
    'Ultimatic',
    'Plain Iambic',
    'Iambic A',
    'Iambic B',
    'Keyahead',
)

# A device whose port name contains this takes the sidetone level on CC64 and
# makes its own sidetone (the "Vail Audio Adapter").
VAIL_AUDIO_MARKER = 'Vail Audio'
# The app's sidetone against the adapter's, matched by ear (W7DA's value).
SIDETONE_SCALE = 0.7


def list_input_ports():
    """Names of available MIDI input ports (empty if rtmidi is missing)."""
    if not HAVE_MIDI:
        return []
    try:
        m = rtmidi.MidiIn()
        ports = m.get_ports()
        del m
        return ports
    except Exception:
        return []


def list_output_ports():
    if not HAVE_MIDI:
        return []
    try:
        m = rtmidi.MidiOut()
        ports = m.get_ports()
        del m
        return ports
    except Exception:
        return []


def _best_port(ports, name):
    """Index of the port best matching name (longest shared prefix), or None.
    MIDI port names carry a trailing instance number that can change, so we
    match on the longest prefix rather than exact equality."""
    best_i, best_len = None, 0
    for i, p in enumerate(ports):
        for alen in range(len(name), 0, -1):
            if p.startswith(name[:alen]) and alen > best_len:
                best_len, best_i = alen, i
                break
    return best_i


class MidiKeyer:
    """Opens a MIDI input and forwards key edges via on_key(down). For a Vail
    adapter it also opens the matching MIDI output and configures it."""

    def __init__(self, on_key, log=None):
        self.on_key = on_key                 # callback(down: bool)
        self.log = log or (lambda *_: None)
        self.midiin = None
        self.midiout = None                  # Vail config out, when applicable
        self.in_name = ''
        self.out_name = ''
        self.is_vail = False
        self._key_is_down = False
        # Last-known settings, resent whenever the adapter (re)opens.
        self.wpm = 20
        self.pitch_hz = 600
        self.keyer_mode = 'Iambic B'
        self.paddles_reversed = False
        self.sidetone_level = 0.5            # 0..1, for a Vail Audio adapter

    # ---------- lifecycle ----------
    def open(self, in_name, is_vail=False):
        """Open the named MIDI input; if is_vail, also open the output and
        push the current configuration. Returns True on success."""
        if not HAVE_MIDI:
            self.log('MIDI support not installed (python-rtmidi).')
            return False
        self.close()
        self.is_vail = is_vail
        try:
            self.midiin = rtmidi.MidiIn()
            ports = self.midiin.get_ports()
            idx = _best_port(ports, in_name)
            if idx is None:
                self.log(f'MIDI input "{in_name}" not found.')
                self.midiin = None
                return False
            self.midiin.open_port(idx)
            self.in_name = ports[idx]
            self.midiin.ignore_types(sysex=True, timing=True, active_sense=True)
            self.midiin.set_callback(self._on_midi)
        except Exception as e:
            self.log(f'MIDI input open failed: {e}')
            self.midiin = None
            return False

        if is_vail:
            self._open_vail_output(in_name)
        self.log(f'Keyer open: {self.in_name}' + (' (Vail)' if is_vail else ''))
        return True

    def _open_vail_output(self, name):
        try:
            self.midiout = rtmidi.MidiOut()
            ports = self.midiout.get_ports()
            idx = _best_port(ports, name)
            if idx is None:
                self.log('Vail MIDI output not found; configuration skipped.')
                self.midiout = None
                return
            self.midiout.open_port(idx)
            self.out_name = ports[idx]
            self.send_initial_state()
        except Exception as e:
            self.log(f'Vail MIDI output open failed: {e}')
            self.midiout = None

    def close(self):
        if self._key_is_down:                # never leave the radio keyed
            try:
                self.on_key(False)
            except Exception:
                pass
            self._key_is_down = False
        for port in (self.midiin, self.midiout):
            if port is not None:
                try:
                    port.close_port()
                except Exception:
                    pass
        self.midiin = None
        self.midiout = None
        self.in_name = ''
        self.out_name = ''

    @property
    def is_vail_audio(self):
        return VAIL_AUDIO_MARKER in self.out_name

    # ---------- MIDI input -> key edges ----------
    def _on_midi(self, event, data=None):
        message, _delta = event
        if len(message) < 3:
            return
        status, _number, velocity = message[0], message[1], message[2]
        kind = status & 0xF0
        if kind == 0x90 and velocity > 0:          # note-on  = key down
            self._set_key(True)
        elif kind == 0x80 or (kind == 0x90 and velocity == 0):   # note-off = up
            self._set_key(False)
        # Control-change / program-change from the device are ignored here.

    def _set_key(self, down):
        if down == self._key_is_down:
            return
        self._key_is_down = down
        try:
            self.on_key(down)
        except Exception as e:
            self.log(f'key forward failed: {e}')

    # ---------- Vail adapter configuration (MIDI out) ----------
    def _send(self, msg):
        if self.midiout is not None:
            try:
                self.midiout.send_message(msg)
            except Exception as e:
                self.log(f'MIDI out failed: {e}')

    def send_initial_state(self):
        self._send([0xB0, 0, 0])             # set MIDI mode
        self.send_keyer_mode()
        self.send_speed()
        self.send_pitch()
        self.send_paddle_swap()
        self.send_sidetone_level()

    def send_keyer_mode(self):
        try:
            idx = VAIL_KEYER_MODES.index(self.keyer_mode)
        except ValueError:
            idx = VAIL_KEYER_MODES.index('Iambic B')
        self._send([0xC0, idx])              # program change

    def send_speed(self):
        # CC1: half the dit length in ms (W7DA: round((1200/wpm)/2)).
        wpm = max(5, min(99, int(self.wpm)))
        self._send([0xB0, 1, max(1, min(127, round(600 / wpm)))])

    def send_pitch(self):
        hz = max(100, min(2000, int(self.pitch_hz)))
        if self.is_vail_audio:
            self._send([0xB0, 65, max(0, min(127, hz // 10))])
        else:
            note = round(69 + 12 * math.log2(hz / 440.0))
            self._send([0xB0, 2, max(0, min(127, note))])

    def send_paddle_swap(self):
        self._send([0xB0, 3, 0x40 if self.paddles_reversed else 0])

    def send_sidetone_level(self):
        # CC64 on a Vail Audio adapter: half-dB steps below full scale, 127 full,
        # 0 off. (Other adapters ignore it / have no audio.)
        if not self.is_vail_audio:
            return
        level = max(0.0, min(1.0, self.sidetone_level))
        if level <= 0:
            value = 0
        else:
            value = max(1, min(127, round(127 + 40 * math.log10(level * SIDETONE_SCALE))))
        self._send([0xB0, 64, value])

    # ---------- setters the UI calls ----------
    def set_wpm(self, wpm):
        self.wpm = int(wpm)
        self.send_speed()

    def set_pitch(self, hz):
        self.pitch_hz = int(hz)
        self.send_pitch()

    def set_keyer_mode(self, mode):
        self.keyer_mode = mode
        self.send_keyer_mode()

    def set_paddles_reversed(self, rev):
        self.paddles_reversed = bool(rev)
        self.send_paddle_swap()

    def set_sidetone_level(self, level):
        self.sidetone_level = max(0.0, min(1.0, float(level)))
        self.send_sidetone_level()
