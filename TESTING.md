# k3panel — Beta Tester Guide

Thanks for helping test **k3panel**, a software control panel for the Elecraft K3
over a RemoteRig RRC‑1258 MkII link. It replaces the physical RRC control box and
K3/0 front panel with an application on your computer — radio control, metering,
audio, CW keying, noise reduction, and a CAT bridge for digital‑mode and logging
software.

This is a **beta**. It works well in day‑to‑day use, but it has mostly been
exercised on one operator's station. The point of this round is to find the edge
cases that only show up across different radios, RRC firmware, networks, and
operating systems. Please report anything odd (see **Reporting bugs** at the end).

---

## What you need

- An **Elecraft K3** (or K3S) at the remote end, connected to a **RemoteRig
  RRC‑1258 MkII** radio‑side box.
- Network reachability from your computer to the radio‑side RRC. A VPN such as
  **Tailscale** is ideal — no port forwarding required.
- The **SIP password** configured on your RRC pair, and the **starting UDP port**
  (RemoteRig default is 13000; k3panel uses that port and the next two).
- macOS, Windows, or Linux. Download the installer for your platform from the
  project's **Releases** page.

> k3panel holds the single RemoteRig link itself. Don't run the physical control
> box and k3panel against the same radio at the same time.

---

## First connection

1. Open k3panel and go to the **Server** tab.
2. Enter the **Radio IP** (the radio‑side RRC's address — a Tailscale IP works),
   the **Start port**, and the **SIP password** (click *Show* to check it).
3. Optionally save it as a **Profile**: type a name (e.g. "Home K3") and click
   **Save**. You can keep several and switch between them from the dropdown.
4. Click **Connect** (at the bottom, or on the Server tab). The round **POWER**
   indicator turns green when the K3 is on and linked.

If it won't connect, double‑check the password (the RRC uses a non‑obvious salted
digest, so a wrong password simply fails) and that the ports match your RRC.

---

## The tabs

- **Radio** — dual VFOs (click a digit then scroll/arrow to tune, or type a
  frequency and press Enter), mode/band/filter, RIT/XIT/split, S/PWR/ALC/SWR
  meters, AF/RF gain, the **Noise** group (SSNR + NB), and the transmit row
  (VOX/PTT, Carrier, ATU, antenna, power). The **CW window** button is here, in
  line with the VFO B row.
- **Receive** — AGC, passband center (IS), CW pitch readout, sidetone/monitor
  level.
- **Transmit** — speech compression, Extended‑SSB, mic gain.
- **Audio** — pick your input/output sound devices, local volume/mute, jitter
  buffer and latency, and the VOX threshold/hang and software mic gain.
- **Bridge** — share the radio's CAT with WSJT‑X / FreeDV / loggers (see below).
- **Server** — connection settings and profiles.

---

## Audio

On the **Audio** tab, choose the **output** device you listen on and the **input**
device for your microphone. Local volume and mute affect only what you hear, not
the radio's AF gain. If you get dropouts, raise the **jitter buffer** slightly.

---

## CW

Open the **CW window** (button on the Radio tab; it also opens automatically when
VFO A is set to CW). It has three tabs:

- **CW** — My Call, WPM (every integer), APF, a Stop button, Call/RST/Nr fields,
  macro buttons, and a type‑ahead box (type text, press Enter to send).
- **Edit** — edit the macro buttons inline (label + CW text). Tags like
  `<MYCALL> <CALL> <RST> <CNTR>` and prosigns `<KN> <AR> <BT> <AS> <SK> <VE>`
  expand when sent.
- **Settings** — sidetone level, QSK toggle, macro grid size, and the **Keying
  device** (MIDI / Vail adapter / serial), with a **Test Key (send PARIS)** button
  to verify keying end‑to‑end.

**VOX vs PTT** (the button on the Radio tab, remembered per mode):
- In **CW**, this drives the K3's VOX. **VOX** = hit‑the‑key transmit (keying
  makes RF). **PTT** = keying gives only sidetone/ALC, and you hold the **PTT**
  button to put RF out. The computer mic never keys the radio in CW.
- In **voice modes**, **VOX** uses the local software VOX (mic opens the
  transmitter) and **PTT** is manual.

**Real‑time keying with a Vail adapter:** on the CW window's Settings tab, set the
Keying device to your Vail adapter and pick its MIDI port. The adapter's keyer
output is forwarded to the radio over RemoteRig's keying channel, and the adapter
makes its own local sidetone (k3panel mutes the radio's laggy one). Needs
`python‑rtmidi` if you run from source; the installers bundle it.

---

## Noise reduction

- **SSNR** (spectral‑subtraction NR) is on the Radio tab's Noise group. Click
  **Calibrate** — it briefly shifts off frequency, samples the band noise, and
  returns, then switches NR on. Pick a **Level** 1–20 (low is gentle; try ~1–3
  for SSB, ~4–8 for CW) and an odd **Offset** (e.g. 1.25 kHz) so calibration lands
  on noise, not a signal.
- **NB** toggles the K3's noise blanker (its level is set at the radio).

---

## CAT bridge (WSJT‑X / FreeDV / logging)

The **Bridge** tab lets other programs use the radio's CAT while k3panel holds the
link. Start the bridge, then point your program at one of the listed **endpoints**.

- **macOS / Linux:** "Virtual serial ports" are created automatically (they appear
  as `/dev/ttys*`). Set WSJT‑X: Rig = *Elecraft K3/K3S*, Serial Port = one of
  those paths, PTT = **CAT**.
- **Windows:** virtual serial ports can't be auto‑created. Install **com0com**,
  make a pair (e.g. COM10↔COM11), put **COM11** in **Serial / COM ports**, start
  the bridge, and set WSJT‑X to **COM10**.
- **Another computer (LAN / Tailscale):** enable **TCP**, set **TCP reachable
  from** to *All interfaces*, start the bridge, and point the remote program at
  the IP:port shown.
- For **digital audio**, use two loopback sound devices and set WSJT‑X's output to
  the RX cable and input to the TX cable on the **Audio** tab. The radio keys
  automatically when the program sends CAT TX.

> The bridge is **unauthenticated**. Only expose it on a trusted network (e.g.
> your Tailscale tailnet) — never forward its port to the open internet.

---

## Known limitations / caveats

- **Beta coverage:** verified mostly on one station. Other K3 / RRC firmware and
  configurations may behave differently — that's what we're testing.
- **macOS builds** occasionally fail to start on GitHub's runners; a re‑run
  usually fixes it. The release still publishes the Linux and Windows installers
  if macOS fails.
- **SIP password and profiles** are stored in your local app settings in plain
  text (same as the single connection always was). This is a local convenience,
  not transmitted anywhere.
- **CW keying timing** fields were verified at one keyer speed on one RRC; if your
  keying sounds off at other speeds, please capture and report it.
- **Split/TX‑on‑VFO‑B:** the per‑mode keying and CW auto‑open key off VFO A (the
  usual transmit VFO).
- Some K3 functions have **no CAT command** (e.g. CW sidetone pitch is read‑only;
  QSK delay is set at the radio) and are noted in the UI where they appear.

---

## Reporting bugs

Please open a **GitHub Issue** on the project with:

1. **Platform and version** — OS, and the k3panel version (shown in the window
   title and on the Server tab).
2. **What you did**, what you expected, and what happened.
3. **Your setup** — K3 vs K3S, RRC firmware if you know it, and how you connect
   (direct / Tailscale / other VPN).
4. For audio or keying issues, the **mode** and whether VOX or PTT, and your
   keying device (paddle via Vail/MIDI, text/macros, etc.).
5. Anything in the status line at the bottom of the window when it happened.

Small, specific reports are the most useful. Thank you for testing — 73.

---

k3panel is free software under the **GNU GPL‑3.0‑or‑later**. See `LICENSE`.
