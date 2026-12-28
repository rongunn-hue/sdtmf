"""Inspect K5-family firmware files as DATA ONLY (no downloaded code is executed). Own decode, same 128-byte key as fw-pack.py."""
import sys,os,struct,hashlib
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from k5pack import OBF,crc16x
def decode(d):
    """-> (flash_bytes, version16, info). Handles packed+CRC(LE), packed w/o CRC, raw."""
    sp=struct.unpack_from('<I',d,0)[0]
    if 0x20000000<=sp<=0x20010000:return d,None,'raw'
    body,info=d,'packed no-crc'
    c=crc16x(d[:-2])
    if d[-2:]==bytes([c&255,c>>8]):body,info=d[:-2],'packed crc-ok(LE)'
    elif d[-2:]==bytes([c>>8,c&255]):body,info=d[:-2],'packed crc-ok(BE)'
    x=bytes(a^OBF[i%len(OBF)] for i,a in enumerate(body))
    return x[:0x2000]+x[0x2010:],x[0x2000:0x2010],info
def report(p):
    d=open(p,'rb').read();fw,ver,info=decode(d)
    sp,rst=struct.unpack_from('<II',fw,0)
    print('%-34s %6d B  %-18s decoded %6d B  ver %-14r SP 0x%08x reset 0x%08x  sha256(decoded) %s'%(os.path.basename(p),len(d),info,len(fw),(ver or b'').split(b'\0')[0],sp,rst,hashlib.sha256(fw).hexdigest()[:16]))
    return fw
if __name__=='__main__':
    r=[report(p) for p in sys.argv[1:]]
    if len(r)>=2:print('first two decoded images identical:',r[0]==r[1])
