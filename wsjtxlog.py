"""
wsjtxlog.py -- emit WSJT-X-compatible "QSO Logged" (type 5) and "Logged ADIF"
(type 12) UDP datagrams so a logging program set up to receive WSJT-X logging
(CQRLOG, Log4OM, JTAlert->DXKeeper/ACLog, N1MM, ...) will log a k3panel QSO.

Wire format (WSJT-X UDP Message Protocol, big-endian / QDataStream Qt_5_2):
  header = magic(0xADBCCBDA u32) + schema(u32) + msgtype(u32) + id(utf8)
  utf8 string = u32 length + bytes; null = 0xFFFFFFFF, empty = length 0
  QDateTime  = qint64 Julian day + u32 ms-since-midnight + u8 timespec(1=UTC)

Only the standard library is used; nothing here imports Qt, so it is easy to
unit-test. A local ADIF record can also be written as a reliable backup.
"""
import socket
import struct

MAGIC = 0xADBCCBDA
SCHEMA = 3                      # Qt_5_4; matches modern WSJT-X, receivers accept >= 2
DEFAULT_ID = 'k3panel'
FAKE_VERSION = '2.7.0'          # version we report in the Heartbeat

MODE_MAP = {'1': 'SSB', '2': 'SSB', '3': 'CW', '4': 'FM', '5': 'AM',
            '6': 'DATA', '7': 'CW', '9': 'DATA'}   # K3 MD code -> ADIF mode

_BANDS = [(0.1357, 0.1378, '2190m'), (1.8, 2.0, '160m'), (3.5, 4.0, '80m'),
          (5.3, 5.45, '60m'), (7.0, 7.3, '40m'), (10.1, 10.15, '30m'),
          (14.0, 14.35, '20m'), (18.068, 18.168, '17m'), (21.0, 21.45, '15m'),
          (24.89, 24.99, '12m'), (28.0, 29.7, '10m'), (50.0, 54.0, '6m'),
          (144.0, 148.0, '2m'), (222.0, 225.0, '1.25m'), (420.0, 450.0, '70cm')]


def band_for_hz(hz):
    mhz = hz / 1e6
    for lo, hi, b in _BANDS:
        if lo <= mhz <= hi:
            return b
    return ''


def with_lookup_tag(ident, on=True):
    """The station id, with WRITELOG added. QLog looks a call up (name, QTH, earlier QSOs) when it gets a grid with it,
    as from WSJT-X, or when the id has WRITELOG in it: that program knows no grids either."""
    return f'{ident} WRITELOG' if on and 'WRITELOG' not in ident else ident


def sideband_for_md(md):
    """The ADIF submode of an SSB contact: 'LSB' or 'USB'. '' in other modes."""
    return {'1': 'LSB', '2': 'USB'}.get(str(md).strip(), '')


def mode_for_md(md):
    return MODE_MAP.get(str(md).strip(), 'CW')


# ---- low-level QDataStream primitives ----
def _u8(n):  return struct.pack('>B', n & 0xff)
def _u32(n): return struct.pack('>I', n & 0xffffffff)
def _u64(n): return struct.pack('>Q', n & 0xffffffffffffffff)


def _qstr(s):
    if s is None:
        return _u32(0xffffffff)          # null
    b = str(s).encode('utf-8')
    return _u32(len(b)) + b


def _qdatetime(dt):
    """dt: a timezone-aware UTC datetime."""
    jdn = dt.date().toordinal() + 1721425    # proleptic-Gregorian ordinal -> Julian Day
    ms = (dt.hour * 3600 + dt.minute * 60 + dt.second) * 1000 + dt.microsecond // 1000
    return struct.pack('>q', jdn) + _u32(ms) + _u8(1)   # timespec 1 = UTC


def _header(msgtype, ident):
    return _u32(MAGIC) + _u32(SCHEMA) + _u32(msgtype) + _qstr(ident)


def qso_logged(dt_off, call, grid, freq_hz, mode, rst_sent, rst_rcvd, tx_pwr,
               comments, name, dt_on, op_call, my_call, my_grid,
               exch_sent='', exch_rcvd='', ident=DEFAULT_ID):
    """WSJT-X 'QSO Logged' message (type 5)."""
    return (_header(5, ident)
            + _qdatetime(dt_off)
            + _qstr(call) + _qstr(grid) + _u64(int(freq_hz)) + _qstr(mode)
            + _qstr(rst_sent) + _qstr(rst_rcvd) + _qstr(tx_pwr)
            + _qstr(comments) + _qstr(name)
            + _qdatetime(dt_on) + _qstr(op_call) + _qstr(my_call) + _qstr(my_grid)
            + _qstr(exch_sent) + _qstr(exch_rcvd))


def logged_adif(adif_text, ident=DEFAULT_ID):
    """WSJT-X 'Logged ADIF' message (type 12)."""
    return _header(12, ident) + _qstr(adif_text)


def _b(v):
    return _u8(1 if v else 0)


def heartbeat(ident=DEFAULT_ID, max_schema=SCHEMA, version=FAKE_VERSION, revision='k3panel'):
    """WSJT-X 'Heartbeat' message (type 0). Loggers/JTAlert use this to discover and
    register the instance by id -- without it, a logged QSO has no known instance to
    attribute to and is ignored."""
    return _header(0, ident) + _u32(max_schema) + _qstr(version) + _qstr(revision)


def status(ident, dial_hz, mode, de_call, de_grid='', dx_call='', report='',
           tx_mode=None, config='Default'):
    """WSJT-X 'Status' message (type 1). Announces current dial/mode/operator so a
    logger can associate and accept the QSO."""
    if tx_mode is None:
        tx_mode = mode
    return (_header(1, ident)
            + _u64(int(dial_hz)) + _qstr(mode) + _qstr(dx_call) + _qstr(report)
            + _qstr(tx_mode) + _b(False) + _b(False) + _b(False)   # tx-enabled/transmitting/decoding
            + _u32(0) + _u32(0)                                    # rx DF / tx DF
            + _qstr(de_call) + _qstr(de_grid) + _qstr('')          # DE call / DE grid / DX grid
            + _b(False)                                            # tx watchdog
            + _qstr('')                                            # sub-mode
            + _b(False)                                            # fast mode
            + _u8(0)                                               # special operation mode
            + _u32(0) + _u32(0)                                    # freq tolerance / T-R period
            + _qstr(config) + _qstr(''))                           # configuration name / tx message


# ---- N3FJP TCP API (ACLog and the contest logs) ----
def n3fjp_add_adif(record):
    """N3FJP 'ADD ADIF RECORD' command for a core ADIF record (ending in <eor>).
    Terminated with CRLF; send over TCP to the N3FJP API port (default 1100)."""
    return '<CMD><ADDADIFRECORD><VALUE>' + record.strip() + '</VALUE></CMD>\r\n'


def send_tcp(host, port, data, timeout=2.0):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, int(port)))
        s.sendall(data.encode('utf-8') if isinstance(data, str) else data)
    finally:
        s.close()


# ---- ADIF text ----
def adif_record(fields):
    """fields: iterable of (name, value); empties are skipped. Returns one record
    ending in <eor>."""
    out = []
    for name, val in fields:
        val = '' if val is None else str(val).strip()
        if val == '':
            continue
        out.append(f'<{name.lower()}:{len(val.encode("utf-8"))}>{val}')
    return ' '.join(out) + ' <eor>\n'


def adif_file_text(record):
    """A complete ADIF 'file' (header + record), as WSJT-X puts in the type-12 msg."""
    return '<adif_ver:5>3.1.0 <programid:7>k3panel <eoh>\n' + record


def send_udp(host, port, *msgs):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for m in msgs:
            s.sendto(m, (host, int(port)))
    finally:
        s.close()
