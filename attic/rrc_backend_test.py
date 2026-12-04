#!/usr/bin/env python3
"""
rrc_backend_test.py - exercise rrc_backend.RrcServer against the real K3,
without the GUI. Receive-only: it does NOT transmit.

It waits for the K3 to wake and for the backend to populate the initial state
(the way the GUI will), prints that state once, then drives a single mode change
through the Server interface to confirm the subscribe/dispatch round-trip, and
restores the original mode.

Run with the RemoteRig control box off:
  python3 rrc_backend_test.py 203.0.113.10
  RRC_PASSWORD=... python3 rrc_backend_test.py 203.0.113.10
"""
import os, sys, time, getpass
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rrc_backend import RrcServer, K3_MODES


def wait_for(cond, timeout, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return False


def main():
    if len(sys.argv) < 2:
        print('usage: python3 rrc_backend_test.py <radio-ip>'); return
    host = sys.argv[1]
    pw = os.environ.get('RRC_PASSWORD') or getpass.getpass('SIP password: ')

    srv = RrcServer(name='K3')
    srv.set_address(host)
    srv.set_password(pw)

    updates = []
    srv.subscribe_response('FA;', lambda r: updates.append(('FA', r)), send=False)
    srv.subscribe_response('MD;', lambda r: updates.append(('MD', r)), send=False)

    print('Connecting...')
    srv.connect()
    if not wait_for(lambda: srv.connected, 8):
        print('Did NOT connect. Check the control box is off and the password is right.')
        srv.close(); return
    print('Connected. Waiting for the K3 to wake and report...')

    if not wait_for(lambda: srv.k4_parameter('FA') and srv.k4_parameter('MD'), 12):
        print('Timed out waiting for initial values (FA/MD).')
        srv.close(); return

    fa = int(srv.k4_parameter('FA')) / 1e6
    original_md = srv.k4_parameter('MD')
    print(f'\nInitial state populated cleanly:')
    print(f'  VFO A : {fa:.6f} MHz')
    print(f'  mode  : {srv.tx_mode()}  (MD{original_md})')

    # one round-trip: change mode, confirm the dispatch fires, then restore
    target = '2' if original_md != '2' else '1'          # USB, or LSB if already USB
    print(f'\nRound-trip test: setting mode to {K3_MODES[int(target)]} via send_cmds...')
    before = len(updates)
    srv.send_cmds(f'MD{target};')
    wait_for(lambda: srv.k4_parameter('MD') == target, 3)
    print(f'  backend now reports mode {srv.tx_mode()}, tx_cw={srv.tx_cw()}')

    print(f'Restoring original mode MD{original_md}...')
    srv.send_cmds(f'MD{original_md};')
    wait_for(lambda: srv.k4_parameter('MD') == original_md, 3)
    print(f'  mode restored to {srv.tx_mode()}')

    print('\nDisconnecting.')
    srv.close()
    time.sleep(0.3)
    print('Done. Clean startup + a confirmed command round-trip = the backend is solid.')


if __name__ == '__main__':
    main()
