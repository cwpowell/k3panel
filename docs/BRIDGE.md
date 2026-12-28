# Bridging the K3 to WSJT-X, FreeDV, and logging software

The radio-side RemoteRig box accepts **one** connection, and `k3panel` holds it.
The **Bridge** tab lets other programs share that one radio by re-exposing the
K3's CAT port locally. The bridge is a transparent K3 CAT pipe: external programs
talk native K3 CAT to a virtual serial port (or a TCP socket), their commands are
forwarded to the real radio over RemoteRig, and every reply the radio sends is
broadcast back to all connected programs — just like a real K3 on a shared serial
bus with auto-info on.

## TCI — WSJT-Z / WSJT-X without audio cables

A program that has a TCI client needs neither the serial ports nor the virtual
audio cables below. One local connection carries CAT, PTT and audio both ways.

1. Connect the panel to the radio, with the **L16** codec (Server tab).
2. On the **Bridge** tab, tick **Enable TCI on port**. The panel remembers it.
3. In WSJT-Z or WSJT-X, Settings > Radio:

   | Setting | Value |
   |---|---|
   | Rig | `TCI Client RX1` |
   | TCI Server | `127.0.0.1:40002` |
   | Use TCI Audio | on |
   | PTT Method | `CAT` |
   | Mode | `Data/Pkt` |
   | Split Operation | `None` or `Fake It` |
   | Poll Interval | 1 s |

4. Into a dummy load, press **Tune** in the program and set the audio with
   **TX level** on the Bridge tab, and the program's **Pwr** slider for fine
   steps, until the K3's ALC shows 4 bars and the 5th just flickers. Set output
   power on the K3, not with the audio.

   In the K4 build of WSJT-Z the **Pwr** slider is the K3's power control
   instead, in watts, and moves with the K3's knob and the panel's PWR slider.
   Its status bar shows SWR while transmitting, if the panel's **Mtr** is on Auto
   or PWR.

Notes:

- The K3 is put in DATA A when the program sets its mode.
- Received audio still plays on the panel's output device. Your microphone, VOX
  and sidetone are not sent while the program transmits.
- Transmitting stops if the program quits, its audio stalls for 2 seconds, or
  you unkey from the panel. The program can't key while you are transmitting.
- Only programs on the same computer can connect.
- WSJT-Z 2.0.23 as published doesn't follow the K3 when you turn its dial; a
  frequency picked in WSJT-Z does reach the K3. The K4 build has that fixed.
- K4 Companion uses port 40001, so both can run at once.

## Start the bridge

1. Connect the panel to the radio (Server tab).
2. On the **Bridge** tab, set how many virtual serial ports you want (one per
   external program — e.g. 2 for "WSJT-X + logger"), optionally enable the TCP
   listener, and click **Start bridge**.
3. The tab shows the endpoint paths, e.g. `/dev/ttys006`. Copy one into each
   program. (On Windows there are no PTYs — use the TCP listener instead.)

The bridge can be started before or after connecting; it keeps running until you
stop it or close the panel.

## CAT (control) — any program

In WSJT-X, FreeDV, or your logger, set:

- **Rig / Radio:** `Elecraft K3/K3S`
- **Serial port:** one of the paths shown on the Bridge tab
- **Baud / data bits / etc.:** anything — a PTY ignores line settings
- **PTT method:** `CAT`  (the bridge turns the radio's `TX;`/`RX;` into keying
  *with* transmit-audio routing — see below). VOX also works.

Run two programs at once by giving each its own port (that's what the "Virtual
serial ports" count is for). Over an internet link CAT has some latency, so if a
program reports CAT timeouts, raise its polling interval / timeout.

## Audio — digital modes (WSJT-X, FreeDV)

CAT is only half of it; the mode's audio has to reach the radio and back. The
panel plays received audio to its **output** device and sends its **input**
device as transmit audio. Connect those to the external program through two
virtual "cables":

```
         RX path:  radio → k3panel OUTPUT → [Cable A] → WSJT-X input
         TX path:  WSJT-X output → [Cable B] → k3panel INPUT → radio
```

- **macOS:** two loopback devices — e.g. two **BlackHole** instances, or two
  **Loopback** (Rogue Amoeba) cables. Assign one to each direction.
- **Linux:** two PipeWire/PulseAudio null sinks.
- **Windows:** two **VB-Cable** devices.

Then:

- On the panel's **Audio** tab: **Output** = Cable A, **Input** = Cable B,
  click **Apply**.
- In WSJT-X: **Input** = Cable A, **Output** = Cable B.

When WSJT-X keys via CAT, the bridge calls the radio's PTT with audio routing on,
so your Cable-B audio is what goes on the air. Set the K3 to `DATA` mode (DATA A
for FT8/FT4). Watch ALC on the Radio tab and keep drive low, as usual for digital.

## Logging software

Point your logger at a **second** virtual serial port as an `Elecraft K3`. It can
read frequency/mode and (for loggers that support it) set them, at the same time
as WSJT-X uses its own port. Because all replies are broadcast to every port,
loggers that expect auto-info updates work naturally.

## TCP option

Enabling TCP makes the bridge also listen on `127.0.0.1:<port>` (default 7373).
Programs or scripts that speak raw K3 CAT over a socket can connect there; it is
also the way to bridge on Windows (e.g. feed a com0com pair from a small
TCP-to-serial shim). Multiple TCP clients may connect at once.

## Notes & limits

- The bridge is a pass-through: every K3 CAT command works because there is a
  real K3 behind it. Only `TX;`/`RX;` are treated specially (for audio routing).
- `PTT via RTS/DTR` is **not** available on a PTY — use CAT or VOX for PTT.
- One program keying while another also tries to key is up to you to avoid, the
  same as sharing any single radio.
