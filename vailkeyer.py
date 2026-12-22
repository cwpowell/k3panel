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
- HaliKey (RimuSystems USB MIDI key/paddle interface): note-on/off on the key
  and paddle contacts (notes 20/21/30) are forwarded as key edges; note 31 is
  its PTT contact and is routed to on_ptt() so it keys PTT, not CW. Pass
  on_ptt=... and ptt_note=31 to enable that split.
- Passthrough (adapter sends raw paddles for a software keyer) needs an app-side
  iambic keyer, which k3panel does not have yet; it is listed but flagged.

MIDI-out configuration of the Vail adapter mirrors W7DA's K4Companion:
  set MIDI mode, keyer mode, speed, pitch, paddle swap, and (Vail Audio) sidetone.
  Pitch: Vail Audio adapter = CC8 in tens of Hz (exact); other Vail = CC2 MIDI note.

rtmidi (python-rtmidi) is imported lazily; if it is not installed, HAVE_MIDI is
False and list_input_ports() returns [] so the app still runs.
"""
import collections
import math
import queue
import threading
import time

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

    def __init__(self, on_key, log=None, on_ptt=None, ptt_note=None,
                 on_dit=None, on_dah=None, dit_note=None, dah_note=None):
        self.on_key = on_key                 # callback(down: bool) -- straight-key / generic
        self.on_ptt = on_ptt                 # callback(down: bool) for the PTT note, or None
        self.ptt_note = ptt_note             # MIDI note meaning PTT (HaliKey=31); None=off
        self.on_dit = on_dit                 # callback(down) for the dit paddle contact
        self.on_dah = on_dah                 # callback(down) for the dah paddle contact
        self.dit_note = dit_note             # MIDI note for the dit contact (HaliKey=20)
        self.dah_note = dah_note             # MIDI note for the dah contact (HaliKey=21)
        self.log = log or (lambda *_: None)
        self.midiin = None
        self.midiout = None                  # Vail config out, when applicable
        self.in_name = ''
        self.out_name = ''
        self.is_vail = False
        self._key_is_down = False
        self._ptt_is_down = False
        self._dit_was_down = False            # note-off is honoured only after its note-on
        self._dah_was_down = False
        self._opened_at = 0.0                  # SETTLE: ignore replayed events just after open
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
        self._opened_at = time.perf_counter()
        self._dit_was_down = self._dah_was_down = False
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
        if self._ptt_is_down and self.on_ptt:   # never leave PTT stuck on
            try:
                self.on_ptt(False)
            except Exception:
                pass
            self._ptt_is_down = False
        for cb in (self.on_dit, self.on_dah):   # release any held paddle contact
            if cb is not None:
                try:
                    cb(False)
                except Exception:
                    pass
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
        if len(message) < 2:
            return
        status = message[0] & 0xF0
        number = message[1]
        # A note-on is a key DOWN whatever its velocity: on a HaliKey the velocity
        # carries the device's own timing (ms since the last message), and 0 just
        # means "no timing" -- it is NOT a note-off. A real note-off is 0x80.
        # (This is why keying dropped: note-on/velocity-0 was being read as an up.)
        if status == 0x90:
            down = True
        elif status == 0x80:
            down = False
        else:
            return                                 # control-change / other: ignored here
        # Ignore events in the first moment after opening: some devices replay old
        # events on connect, which would key spuriously.
        if time.perf_counter() - self._opened_at < 0.5:
            return
        # PTT note (HaliKey 31) -> PTT, so it doesn't key CW. Dit/dah paddle notes
        # -> the software keyer. Everything else -> a straight-key/generic edge.
        if self.ptt_note is not None and number == self.ptt_note:
            self._set_ptt(down)
        elif self.on_dit is not None and number == self.dit_note:
            if down:
                self._dit_was_down = True
                self.on_dit(True)
            elif self._dit_was_down:               # up only after a matching down
                self._dit_was_down = False
                self.on_dit(False)
        elif self.on_dah is not None and number == self.dah_note:
            if down:
                self._dah_was_down = True
                self.on_dah(True)
            elif self._dah_was_down:
                self._dah_was_down = False
                self.on_dah(False)
        else:
            self._set_key(down)                    # straight key / generic contact

    def _set_key(self, down):
        if down == self._key_is_down:
            return
        self._key_is_down = down
        try:
            self.on_key(down)
        except Exception as e:
            self.log(f'key forward failed: {e}')

    def _set_ptt(self, down):
        if down == self._ptt_is_down or self.on_ptt is None:
            return
        self._ptt_is_down = down
        try:
            self.on_ptt(down)
        except Exception as e:
            self.log(f'ptt forward failed: {e}')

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
            # A Vail Audio adapter takes its sidetone pitch on CC8, in tens of Hz
            # (W7DA K4Companion 2.5). This is exact -- 600 Hz plays as 600 Hz.
            # (It was CC65 here, which the adapter ignores, so it sat at its stock
            # pitch.) Other Vail adapters take a MIDI note on CC2 below, which
            # rounds to the nearest semitone: 600 Hz -> note 74 = 587 Hz.
            self._send([0xB0, 8, max(0, min(127, hz // 10))])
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


# ---- software iambic keyer --------------------------------------------------
# The iambic decision logic (choose_element / paddle_timestamps) derives from
# W7DA's K4Companion keyer, and the edge-stamping/burst structure from NK8O's
# FT-991a-Companion, where this approach was proven: each element's two edges are
# sent stamped with their INTENDED times, so the RemoteRig box reproduces the
# spacing exactly however the sending computer is scheduled.

_IK_LOOKAHEAD = 0.003          # the next element is chosen this long before it starts
_IK_MAX_BURST = 30.0           # a paddle held this long with no break is taken to be stuck


def _sleep_until(when):
    """Sleep until perf_counter() reaches `when`, accurately: sleep most of it,
    then busy-spin the last ~1.5 ms so OS timer coalescing can't add jitter."""
    while True:
        left = when - time.perf_counter()
        if left <= 0:
            return
        time.sleep(left - 0.0015 if left > 0.003 else 0)


class IambicKeyer:
    """Turns HaliKey (or any raw-paddle) dit/dah contacts into timed CW elements.

    A dedicated thread does nothing but key. A burst begins the instant a paddle
    closes -- the first key-down is sent on the paddle's own callback thread, so
    there is no wait for the keyer thread -- and after each element the next is
    chosen from the paddle-event history (choose_element). Edges are delivered in
    real time with plain sleeps, exactly as the Test Key does (which keys the box
    reliably): key down, hold for the element, key up, wait the gap. No element is
    sent ahead of its time. Modes: 'Iambic A', 'Iambic B' ('Plain Iambic'->A,
    'Ultimatic'->B). 'Straight Key (cootie)'/'Bug'/other -> contacts key directly."""

    DIT_DOWN, DIT_UP, DAH_DOWN, DAH_UP = 'dit_down', 'dit_up', 'dah_down', 'dah_up'
    _CLOSE = object()

    def __init__(self, send_key, tone=None, wpm=20, mode='Iambic B',
                 weight=1.0, dit_mem_percent=33, log=None):
        self.send_edge = send_key          # callback(down: bool, at: float|None)
        self.tone = tone or (lambda *a: None)   # callback(down: bool, at: float|None)
        self.log = log or (lambda *_: None)
        self.memory_percent = max(0, min(90, int(dit_mem_percent)))
        self.weighting = weight
        self.set_mode(mode)
        self.set_wpm(wpm)
        self.stamps = {self.DIT_UP: 0.0, self.DAH_UP: 0.0,
                       self.DIT_DOWN: 0.0, self.DAH_DOWN: 0.0}
        self.history = collections.deque(maxlen=128)
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.key_down = False
        self._in_burst = False
        self._prestarted = False           # a first key-down placed on the paddle thread
        self._prestart_ts = 0.0            # when that first key-down was keyed
        self._abort = False
        self._closed = False
        self.thread = None

    # ---- configuration ----
    def set_mode(self, mode):
        m = (mode or '').lower()
        if 'iambic a' in m or 'plain' in m:
            self.mode = 'iambic-a'
        elif 'iambic' in m or 'ultimatic' in m:
            self.mode = 'iambic-b'
        else:
            self.mode = 'direct'           # cootie / straight / bug: contacts key directly

    def set_wpm(self, wpm):
        self.wpm = max(5, min(99, int(wpm)))
        # Standard PARIS timing: 1 unit = 1200/wpm ms, so the set WPM is the true
        # WPM. (The old 1000/wpm ran ~3-5 WPM fast -- 27 sounded like ~32.)
        unit = 1.2 / self.wpm
        delta = (1 - self.weighting) / (1 + self.weighting)
        self.dit_seconds = unit * (1 - delta)
        self.dah_seconds = 3 * unit * (1 - delta)
        self.gap_seconds = unit * (1 + delta)

    def set_weight(self, w):
        self.weighting = max(0.5, min(1.5, float(w)))
        self.set_wpm(self.wpm)

    def set_dit_mem_percent(self, pct):
        self.memory_percent = max(0, min(90, int(pct)))

    # ---- paddle inputs (from the MIDI callback thread) ----
    def set_dit(self, down):
        self.paddle(self.DIT_DOWN if down else self.DIT_UP)

    def set_dah(self, down):
        self.paddle(self.DAH_DOWN if down else self.DAH_UP)

    def paddle(self, event, timestamp=None):
        ts = time.perf_counter() if timestamp is None else timestamp
        if self.mode == 'direct':
            with self.lock:
                self.stamps[event] = ts
                dit_held = self.stamps[self.DIT_DOWN] > self.stamps[self.DIT_UP]
                dah_held = self.stamps[self.DAH_DOWN] > self.stamps[self.DAH_UP]
                want = dit_held or dah_held
                if want != self.key_down:
                    self.key_down = want
                    self._edge(want, ts)
            return
        prestart = False
        with self.lock:
            self.stamps[event] = ts
            self.history.append((ts, event))
            # Place a burst's first key-down right here, on the paddle's own
            # thread, so the key speaks at once instead of after the keyer thread
            # is scheduled. The keyer thread then takes over the element's length.
            if (event in (self.DIT_DOWN, self.DAH_DOWN)
                    and not self._in_burst and not self._prestarted):
                self._prestarted = True
                self._prestart_ts = ts
                self.key_down = True
                prestart = True
        if prestart:
            self._edge(True, ts)               # key down now, stamped at the contact time
            self.tone(True, ts)
        self.queue.put(event)

    # ---- lifecycle ----
    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self._closed = False
        self.thread = threading.Thread(target=self._run, name='iambic', daemon=True)
        self.thread.start()

    def stop(self):
        self._closed = True
        self._abort = True
        self.queue.put(self._CLOSE)
        self.release()

    def release(self):
        with self.lock:
            if self.key_down:
                self.key_down = False
                self._edge(False)          # immediate key-up (stamped now)
            self.tone(False)

    def _edge(self, down, at=None):
        try:
            self.send_edge(down, at)
        except Exception as e:
            self.log(f'key forward failed: {e}')

    # ---- paddle reads ----
    def paddle_timestamps(self, as_of=None):
        # Snapshot under the lock: the MIDI thread writes stamps/history as this
        # one reads, and iterating the deque while it is appended to can raise.
        with self.lock:
            stamps = dict(self.stamps)
            hist = None if as_of is None else tuple(self.history)
        names = (self.DIT_UP, self.DAH_UP, self.DIT_DOWN, self.DAH_DOWN)
        if as_of is None:
            return tuple(stamps[n] for n in names)
        found = {}
        for ts, ev in reversed(hist):
            if ts > as_of or ev in found:
                continue
            found[ev] = ts
            if len(found) == 4:
                break
        return tuple(found.get(n, stamps[n] if stamps[n] <= as_of else 0.0)
                     for n in names)

    def choose_element(self, previous_elt, previous_look_ts, previous_heard_ts, as_of=None):
        dit_up_ts, dah_up_ts, dit_down_ts, dah_down_ts = self.paddle_timestamps(as_of)
        dit_up_memory_delay = self.memory_percent / 100.0 * (self.dah_seconds + self.gap_seconds)
        heard, look = previous_heard_ts, previous_look_ts
        dit_held = dit_down_ts > dit_up_ts
        dah_held = dah_down_ts > dah_up_ts
        dit, dah = dit_held, dah_held
        if previous_elt is not None:
            # a dit closed during a dah is remembered (iambic A and B)
            dit = dit or (previous_elt == '-' and dit_down_ts > heard)
            if self.mode == 'iambic-b':
                dit_tapped = dit_down_ts > look and dit_up_ts - look > dit_up_memory_delay
                dit_squeeze_released = not dah_held and dit_up_ts - heard > dit_up_memory_delay
                dit = dit or (previous_elt == '-' and (dit_tapped or dit_squeeze_released))
                dah_tapped = dah_down_ts > look and dah_up_ts > look
                dah_squeeze_released = not dit_held and dah_up_ts > heard
                dah = dah or (previous_elt == '.' and (dah_tapped or dah_squeeze_released))
        if dit and dah:
            if previous_elt is None:
                return '-' if dah_down_ts < dit_down_ts else '.'   # the one closed first
            return '-' if previous_elt == '.' else '.'             # a squeeze alternates
        if dit:
            return '.'
        if dah:
            return '-'
        return None

    # ---- the keyer thread ----
    def _run(self):
        while not self._closed:
            try:
                item = self.queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if self._closed or item is self._CLOSE:
                return
            if self.mode != 'direct':
                # A burst must never be able to kill this thread -- that would stop
                # all keying until the device is re-selected. Any error ends the
                # burst cleanly (key up) and waits for the next paddle event.
                try:
                    self._burst()
                except Exception as e:
                    self.log(f'keyer burst error (recovered): {e!r}')
                    self.release()

    def _burst(self):
        self._abort = False
        with self.lock:
            self._in_burst = True
            prestarted = self._prestarted
            prestart_ts = self._prestart_ts
            self._prestarted = False
        elements = []
        try:
            elt = self.choose_element(None, None, None)
            if elt is None:
                return                             # a bounce: nothing is actually held
            # Absolute perf_counter grid: every element and gap is placed against
            # `start`, which only ever advances by exact element+gap lengths, so no
            # amount of between-element work (choose_element, the lock) can stretch
            # a gap -- that was the source of the stutter when going dah->dit. Edges
            # are still delivered in real time (sleep_until lands them on the grid),
            # not ahead, so the box keys them exactly as the Test Key does.
            if prestarted:
                start = prestart_ts                # key already down since the contact closed
            else:
                start = time.perf_counter()
                self.key_down = True
                self._edge(True, start)            # stamped at the grid, not send time
                self.tone(True, start)
            heard = start
            look = start
            while not self._abort and not self._closed:
                elements.append(elt)
                tone = self.dah_seconds if elt == '-' else self.dit_seconds
                # Every edge carries its intended grid time, so the mark and the gap
                # are exact however this thread is scheduled (the key-up was landing
                # a few ms late, which made marks long and gaps short). The sidetone
                # is paced in real time by sleep_until.
                _sleep_until(start + tone)
                self._edge(False, start + tone)
                self.tone(False, start + tone)
                self.key_down = False
                next_start = start + tone + self.gap_seconds
                # Choose the next element during the gap, a hair before it is due,
                # so the decision never delays the down that lands on the grid.
                _sleep_until(next_start - _IK_LOOKAHEAD)
                if self._abort or self._closed:
                    break
                if time.perf_counter() - start > _IK_MAX_BURST:
                    self.log('keyer: paddle held too long -- released; reopen to key')
                    break
                nxt = self.choose_element(elt, look, heard, as_of=next_start)
                look = next_start - _IK_LOOKAHEAD
                if nxt is None:
                    break                          # paddles released: burst ends
                _sleep_until(next_start)           # land the next key-down on the grid
                self.key_down = True
                self._edge(True, next_start)
                self.tone(True, next_start)
                heard = next_start
                elt, start = nxt, next_start
        finally:
            with self.lock:
                if self.key_down:
                    self.key_down = False
                    self._edge(False)              # never leave the key down
                self.tone(False)
                self._in_burst = False
                self._prestarted = False
            if elements:
                self.log('keyer: ' + ''.join(elements))
