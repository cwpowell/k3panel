# RemoteRig RRC-1258 MkII — wire-protocol notes

Notes gathered while building `rrclink.py` by observing an RRC-1258 MkII pair on
the wire and from the public Elecraft K3 Programmer's Reference. The RemoteRig
details are from traffic analysis, not vendor documentation, so treat them as
"observed to work" rather than authoritative.

## UDP ports

With the "starting port" `P` (default `45025`), three contiguous UDP ports are
used:

| Port  | Purpose                                            |
|-------|----------------------------------------------------|
| `P`   | SIP signalling (session setup/teardown, keepalive) |
| `P+1` | RTP audio                                           |
| `P+2` | Control / CAT / CW / panel channel                 |

## SIP authentication (the proprietary bit)

The RRC uses SIP digest auth, but with a vendor salt. The HA1 is:

```
HA1 = MD5("1258:microbit:" + SALT + password)        SALT = "x5atd"
```

i.e. user = `1258`, realm = `microbit`, and the password is prefixed with the
constant salt `x5atd` before hashing. HA2 and the final response follow standard
RFC 2617 digest. This salt was recovered by decompiling the RRCMicro .NET client;
it is the one piece that stops a stock SIP stack from authenticating.

## Control channel (port P+2)

Each datagram on the control channel begins with a one-byte channel tag:

| Tag  | Direction        | Meaning                                       |
|------|------------------|-----------------------------------------------|
| `00` | both             | panel (K3 ⇄ K3/0 front-panel) binary traffic  |
| `01` | handshake        | session handshake                             |
| `02` | control → radio  | `Dummy;` keepalive                            |
| `03` | radio → control  | **K3 CAT replies** (ASCII, `;`-terminated)    |
| `05` | control → radio  | CW keying (timed key-down/up events)          |
| `06` | control → radio  | **K3 CAT commands** (ASCII, `;`-terminated)   |

### Important: CAT reply framing

The channel-03 CAT reply stream is chopped into UDP datagrams at arbitrary byte
boundaries, so a single `;`-terminated message can straddle two packets. A
receiver **must** accumulate channel-03 bytes and only act on complete,
`;`-terminated messages, carrying any partial tail into the next datagram.
Splitting each datagram independently corrupts high-rate replies (e.g. the `BG`
bar-graph flood during transmit) while sparse replies survive — a subtle bug.
`rrclink.py` buffers per channel for this reason.

## Audio (port P+1)

RTP, payload type 102, L16 (16-bit signed PCM), 8 kHz mono, 20 ms frames
(160 samples). Each packet is a 12-byte RTP header, then a 4-byte prefix
`00 00 a0 00`, then 160 little-endian int16 samples. A fixed SSRC is used.

## CW keying (channel 05)

Key events are sent as timed messages (duration in ms + key up/down) with a small
sequence byte, letting the radio reproduce the keying locally rather than relying
on audio latency.

## K3 CAT specifics worth noting

- `AI2;` auto-info echoes **front-panel** changes only, not CAT-commanded ones;
  a UI must update itself locally when it sends a set command.
- Metering during transmit uses `BG` (bar graph) with `TM` selecting what `BG`
  reports (power vs ALC), plus `SW` for SWR.
- Some functions have **no** CAT command on the K3 (e.g. CW sidetone pitch is
  read-only via `CW`; there is no SSB TX-bandwidth command). These are noted in
  the UI where they appear.
