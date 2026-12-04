#!/usr/bin/env python3
"""digest_probe.py - tries many variants of the RemoteRig login calculation against
the two logins captured on 2026-11-29, using your password locally. Nothing is sent
over the network and the password is never printed.  Usage: python3 digest_probe.py"""
import hashlib, itertools, sys
# (nonce, response) pairs captured from a real login. Fill these in from your
# own SIP capture to re-run the probe; left empty in the public repo.
CAP=[]
H=lambda s: hashlib.md5(s.encode('latin1')).hexdigest()
def variants(pw):
    pws={pw, pw.strip(), pw.lower(), pw.upper()}
    users=['1258','','microbit','RRC1258','admin','user','192.0.2.1','192.0.2.2']
    realms=['microbit','','Microbit','MICROBIT']
    uris=['sip:203.0.113.10','sip:203.0.113.10:45025','203.0.113.10','sip:1258@203.0.113.10','']
    meths=['INVITE','ACK','REGISTER','']
    for p in pws:
        for u,r in itertools.product(users,realms):
            for ha1 in (H(f'{u}:{r}:{p}'), H(f'{u}:{r}:{p}').upper(), H(p), H(f'{r}:{p}'), H(f'{p}:{r}')):
                for m,uri in itertools.product(meths,uris):
                    for ha2 in (H(f'{m}:{uri}'),H(f'{m}:{uri}').upper(),H(uri),H(m)):
                        for n,resp in CAP:
                            for cand,desc in ((H(f'{ha1}:{n}:{ha2}'),'std'),(H(f'{ha1}:{n}:{ha2}'.upper()),'upper'),
                                              (H(f'{ha1}{n}{ha2}'),'noColon'),(H(f'{n}:{ha1}:{ha2}'),'nonceFirst')):
                                if cand==resp: yield (p,u,r,m,uri,desc)
    for p in pws:
        for n,resp in CAP:
            for c,d in ((H(p+n),'pw+n'),(H(n+p),'n+pw'),(H(f'{p}:{n}'),'pw:n'),(H(f'{n}:{p}'),'n:pw')):
                if c==resp: yield (p,d)
if __name__=='__main__':
    import getpass, os
    pw=os.environ.get('RRC_PASSWORD') or getpass.getpass('SIP password: ')
    found=list(variants(pw))
    if not found:
        print('No variant matched. The password typed may differ from the one the boxes use.')
    for f in found[:5]:
        print('MATCH:', f[1:])   # password itself is not printed
