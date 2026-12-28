"""Quansheng UV-K5 V3 / UV-K1 family (PY32F071, bootloader 7.x) flasher over the AIOC radio-serial port (if02).
NOT for V1/V2 radios (DP32G030, bootloader 2.00.06 / 5.00.01): this refuses them.
Protocol written from the published reference (knoinok/quansheng_toolkit kradio/dfu.py, which mirrors the web flasher), re-implemented here; no downloaded code is run.
  k5v3flash.py check                                listen for the bootloader beacon only, sends NOTHING
  k5v3flash.py verify FILE                          checks the image offline (no radio access)
  k5v3flash.py flash FILE --yes-write [--log F]     handshake, then write 256-byte pages
Packet on the wire: AB CD | len u16 LE | XOR16( inner + CRC16 ) | DC BA ; inner = type u16 | data_len u16 | data (padded to even), len = len(inner)"""
import sys,os,time,struct
import glob
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from k5pack import crc16x
from inspect_fw import decode
PORT = (sorted(glob.glob("/dev/serial/by-id/*AIOC*-if02")) or ["AIOC-not-found"])[0]
KEY=bytes([0x16,0x6c,0x14,0xe6,0x2e,0x91,0x0d,0x40,0x21,0x35,0xd5,0x40,0x13,0x03,0xe9,0x80])
MSG_BEACON,MSG_BLVER,MSG_PROG,MSG_PROG_RESP=0x0518,0x0530,0x0519,0x051A
ALLOWED_BOOTLOADERS={'7.00.07'}                    # UV-K5 V3 / UV-K1(8) v3 only
FLASH_BASE,APP_LEN=0x08002800,118*1024             # from the V3 linker script (armel Core/py32f071xb.ld)
PAGE=256
def xor(d):return bytes(b^KEY[i%16] for i,b in enumerate(d))
def build(t,data=b''):
    inner=struct.pack('<HH',t,len(data))+data
    if len(inner)&1:inner+=b'\0'
    return b'\xab\xcd'+struct.pack('<H',len(inner))+xor(inner+struct.pack('<H',crc16x(inner)))+b'\xdc\xba'
def parse(fr):
    n=struct.unpack('<H',fr[2:4])[0]
    assert fr[:2]==b'\xab\xcd' and fr[-2:]==b'\xdc\xba' and len(fr)==n+8
    inner=xor(fr[4:4+n+2])[:n]                    # inbound CRC not validated (bootloader sends a placeholder)
    t,dl=struct.unpack_from('<HH',inner,0);return t,inner[4:4+dl]
class Port:
    def __init__(s):
        import serial
        s.s=serial.Serial(PORT,38400,timeout=0.05);s.s.dtr=True;s.buf=b''
    def send(s,pkt):s.s.write(pkt);s.s.flush()
    def msgs(s,wait=0.2):
        t0=time.time();out=[]
        while True:
            s.buf+=s.s.read(1024)
            while True:
                i=s.buf.find(b'\xab\xcd')
                if i<0:s.buf=s.buf[-1:];break
                s.buf=s.buf[i:]
                if len(s.buf)<4:break
                n=s.buf[2]|s.buf[3]<<8
                if len(s.buf)<n+8:break
                fr=s.buf[:n+8]
                if fr[-2:]!=b'\xdc\xba':s.buf=s.buf[1:];continue
                s.buf=s.buf[n+8:]
                try:out.append(parse(fr))
                except Exception:pass
            if out or time.time()-t0>wait:return out
def beacon(P,timeout=8):
    t0=time.time()
    while time.time()-t0<timeout:
        for t,d in P.msgs():
            if t==MSG_BEACON and len(d)>=32:
                return d[:16],d[16:32].split(b'\0')[0].decode('ascii','replace')
    raise SystemExit('no bootloader beacon in %g s. Radio must be in flash mode (hold PTT, power on, keep holding ~3 s).'%timeout)
def load_image(path):
    d=open(path,'rb').read();fw,ver,info=decode(d)
    sp,rst=struct.unpack_from('<II',fw,0)
    assert 0x20000000<=sp<=0x20010000,'initial stack pointer 0x%08x is not in RAM'%sp
    assert FLASH_BASE<=(rst&~1)<FLASH_BASE+APP_LEN and rst&1,'reset vector 0x%08x is not in the V3 app flash window (this looks like a firmware for another chip)'%rst
    assert len(fw)<=APP_LEN,'image %d B larger than the %d B app window'%(len(fw),APP_LEN)
    return fw,info
def main():
    a=sys.argv[1:]
    if not a or a[0] not in('check','verify','flash'):raise SystemExit(__doc__)
    if a[0]=='verify':
        fw,info=load_image(a[1]);print('image OK for the V3 window: %d B, %s, %d pages'%(len(fw),info,(len(fw)+PAGE-1)//PAGE));return
    P=Port();uid,bl=beacon(P)
    print('bootloader %s  UID %s'%(bl,uid.hex()))
    if bl not in ALLOWED_BOOTLOADERS:raise SystemExit('REFUSING: bootloader %r is not in the allowed list %s (this tool is only for UV-K5 V3 / 7.00.07).'%(bl,sorted(ALLOWED_BOOTLOADERS)))
    if a[0]=='check':return
    path=a[1]
    if '--yes-write' not in a:raise SystemExit('refusing to write without --yes-write')
    fw,info=load_image(path);npg=(len(fw)+PAGE-1)//PAGE
    log=open(a[a.index('--log')+1],'a') if '--log' in a else None
    def say(s):
        print(s,flush=True)
        if log:log.write(time.strftime('%T ')+s+'\n');log.flush()
    say('image %s: %d B, %s, %d pages'%(os.path.basename(path),len(fw),info,npg))
    bl4=bl.encode()[:4].ljust(4,b'\0');sent=0;t0=time.time()
    while sent<3 and time.time()-t0<6:
        for t,d in P.msgs():
            if t==MSG_BEACON:P.send(build(MSG_BLVER,bl4));sent+=1;time.sleep(0.05);break
    if sent<3:raise SystemExit('handshake incomplete (%d/3); nothing written'%sent)
    P.msgs(0.1);say('handshake done; writing')
    ts=int(time.time())&0xffffffff;errs=0
    for k in range(npg):
        pg=fw[k*PAGE:(k+1)*PAGE].ljust(PAGE,b'\0')
        pkt=build(MSG_PROG,struct.pack('<IHH',ts,k,npg)+b'\0'*4+pg)
        for attempt in range(4):
            P.send(pkt);ok=None;t1=time.time()
            while time.time()-t1<3.0 and ok is None:
                for t,d in P.msgs(0.1):
                    if t==MSG_PROG_RESP and len(d)>=8:
                        idx,err=struct.unpack_from('<HH',d,4)
                        if idx==k:ok=(err==0);code=err;break
            if ok:break
            say('page %d: %s (attempt %d)'%(k,'no reply' if ok is None else 'error 0x%04x'%code,attempt+1))
        else:raise SystemExit('page %d/%d FAILED; stopped. Radio stays in flash mode: power-cycle with PTT held and retry.'%(k,npg))
        if k%20==0 or k==npg-1:say('page %d/%d  %.0f%%  %.0fs'%(k+1,npg,100*(k+1)/npg,time.time()-t0))
    say('all %d pages acknowledged. Radio should reboot into the new firmware; if not, power-cycle normally.'%npg)
if __name__=='__main__':main()
