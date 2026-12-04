# Bridging the K3 to WSJT-X, FreeDV, and logging software

The radio-side RemoteRig box accepts **one** connection, and `k3panel` holds it.
The **Bridge** tab lets other programs share that one radio by re-exposing the
K3's CAT port locally. The bridge is a transparent K3 CAT pipe: external programs
talk native K3 CAT to a virtual serial port (or a TCP socket), their commands are
forwarded to the real radio over RemoteRig, and every reply the radio sends is
broadcast back to all connected programs — just like a real K3 on a shared serial
bus with auto-info on.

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
