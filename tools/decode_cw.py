#!/usr/bin/env python3
"""
decode_cw.py - decode RemoteRig control-channel datagrams from a pcap capture,
focusing on the CW keying channel (tag 0x05).

Capture a real keying session from the physical RemoteRig control box (the box
actually keying the radio) and recover the exact channel-05 wire format.

Dependency-light: pure-Python classic-pcap reader (what `tcpdump -w` writes).

Usage:
  python3 decode_cw.py capture.pcap                 # control port defaults to 45027
  python3 decode_cw.py capture.pcap --port 45027    # your base port + 2
  python3 decode_cw.py capture.pcap --all           # show every channel tag

Channel tags (first payload byte):
  00 panel  01 handshake  02 keepalive  03 CAT in  05 CW keying  06 CAT out

The verified channel-05 format (from a 15 WPM capture) is:
  [0x05][uint32 LE ms][key: 1=down/0=up][wpm][dit_ms = 1000//wpm][seq byte]
"""
import argparse
import struct

PCAP_MAGIC_LE = 0xA1B2C3D4
PCAP_MAGIC_BE = 0xD4C3B2A1
PCAP_MAGIC_NS_LE = 0xA1B23C4D
PCAP_MAGIC_NS_BE = 0x4D3CB2A1


def read_pcap(path):
    with open(path, 'rb') as f:
        hdr = f.read(24)
        if len(hdr) < 24:
            raise SystemExit('not a pcap file (too short)')
        magic = struct.unpack('<I', hdr[:4])[0]
        if magic in (PCAP_MAGIC_LE, PCAP_MAGIC_NS_LE):
            endian, nano = '<', magic == PCAP_MAGIC_NS_LE
        elif magic in (PCAP_MAGIC_BE, PCAP_MAGIC_NS_BE):
            endian, nano = '>', magic == PCAP_MAGIC_NS_BE
        else:
            raise SystemExit('not a classic pcap (re-capture with `tcpdump -w file`)')
        _maj, _min, _tz, _sig, _snap, link_type = struct.unpack(endian + 'HHiIII', hdr[4:24])
        while True:
            rec = f.read(16)
            if len(rec) < 16:
                return
            ts_sec, ts_frac, incl, _orig = struct.unpack(endian + 'IIII', rec)
            data = f.read(incl)
            if len(data) < incl:
                return
            ts = ts_sec + (ts_frac / 1e9 if nano else ts_frac / 1e6)
            yield ts, link_type, data


def l2_payload(link_type, pkt):
    if link_type == 1:                 # Ethernet
        if len(pkt) < 14:
            return None, b''
        etype = struct.unpack('>H', pkt[12:14])[0]
        off = 14
        while etype == 0x8100 and len(pkt) >= off + 4:
            etype = struct.unpack('>H', pkt[off + 2:off + 4])[0]
            off += 4
        return etype, pkt[off:]
    if link_type == 0:                 # BSD/macOS loopback
        return 0x0800, pkt[4:]
    if link_type in (101, 12):         # raw IP
        return 0x0800, pkt
    if link_type == 113:               # Linux cooked
        return (struct.unpack('>H', pkt[14:16])[0], pkt[16:]) if len(pkt) >= 16 else (None, b'')
    if link_type == 276:
        return (struct.unpack('>H', pkt[0:2])[0], pkt[20:]) if len(pkt) >= 20 else (None, b'')
    return None, b''


def udp_of(l3):
    if len(l3) < 20 or (l3[0] >> 4) != 4:
        return None
    ihl = (l3[0] & 0x0F) * 4
    if l3[9] != 17 or len(l3) < ihl + 8:
        return None
    sport, dport, ulen, _sum = struct.unpack('>HHHH', l3[ihl:ihl + 8])
    return sport, dport, l3[ihl + 8:ihl + 8 + max(0, ulen - 8)]


def describe_05(body):
    out = [f'len={len(body)}']
    if len(body) >= 4:
        out.append(f'[:4] LE={struct.unpack("<I", body[:4])[0]}')
    if len(body) >= 7:
        out.append(f'key={body[4]} wpm={body[5]} dit_ms={body[6]}')
    if len(body) >= 2:
        out.append(f'seq={body[-1]}')
    return '  '.join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pcap')
    ap.add_argument('--port', type=int, default=45027,
                    help='RemoteRig control port (your base port + 2); default 45027')
    ap.add_argument('--all', action='store_true', help='show every channel tag')
    args = ap.parse_args()

    names = {0: 'panel', 1: 'handshake', 2: 'keepalive',
             3: 'CAT-in', 5: 'CW-KEY', 6: 'CAT-out'}
    counts = {}
    first_ts = None
    last_05 = None
    n = 0
    for ts, link, pkt in read_pcap(args.pcap):
        etype, l3 = l2_payload(link, pkt)
        if etype not in (0x0800, None):
            continue
        u = udp_of(l3)
        if not u:
            continue
        sport, dport, payload = u
        if args.port not in (sport, dport) or not payload:
            continue
        tag = payload[0]
        counts[tag] = counts.get(tag, 0) + 1
        if first_ts is None:
            first_ts = ts
        if not args.all and tag != 0x05:
            continue
        rel = (ts - first_ts) * 1000.0
        dstr = ''
        if tag == 0x05:
            delta = '' if last_05 is None else f'  +{(ts - last_05) * 1000:7.1f}ms'
            last_05 = ts
            dstr = '  ' + describe_05(payload[1:]) + delta
        print(f'{rel:9.1f}ms  {sport}->{dport}  tag={tag:02x} {names.get(tag, "?"):9}  '
              f'{payload.hex(" ")}{dstr}')
        n += 1

    print('\n--- summary ---')
    if first_ts is None:
        print(f'No UDP packets on port {args.port} found. Check --port (base+2).')
        return
    for tag in sorted(counts):
        print(f'  tag {tag:02x} {names.get(tag, "?"):10} : {counts[tag]}')
    print(f'\nShown {n} datagram(s). The 0x05 rows are the CW keying edges.')


if __name__ == '__main__':
    main()
