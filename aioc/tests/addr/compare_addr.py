#!/usr/bin/env python3
"""PC-side check of the firmware C code against the Python reference. Run from the project dir:  python3 tests/addr/compare_addr.py"""
import os, random, subprocess, sys, struct
H = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
T = os.environ.get("TMPDIR", "/tmp") + "/addr_test"; os.makedirs(T, exist_ok=True)
sys.path.insert(0, H + "/tools"); sys.path.insert(0, os.path.expanduser("~/aioc"))
import sdtmf_addr as A
import k5remote as K5
for n in ("addr_cli", "k5_cli"):
    subprocess.run(["gcc", "-O1", "-Wall", "-Wextra", "-fsanitize=address,undefined", "-o", f"{T}/{n}", f"{H}/tests/addr/{n}.c"], check=True)
random.seed(7)
CH = [chr(c) for c in range(32, 127)]
calls = ["N0XYZ", "N0AB", "K1ABC", "K1ABC-7", "N0XYZ-15", "CQ", "ALL", "n0call", "AB1CDEF", "naw", "N0XYZ-16", "N0XYZ-07", "A", "KB1X-3", "W1AW"]
cases = []
for i in range(3000):
    d, s = random.choice(calls), random.choice(calls)
    n = random.choice([0, 1, 5, 40, 100, 109, 110, 111, 112, 113, 120, 127, 128, 129, 250, 300, 500])
    body = "".join(random.choice(CH) for _ in range(n))
    if random.random() < 0.05: body += random.choice(["\n", "\t", "\x01", "é"])
    cases.append((d, s, body))
inp = "".join(f"{d}\t{s}\t{b.replace(chr(10),chr(10)) if False else b}\n" for d, s, b in cases if "\n" not in b and "é" not in b)
sel = [c for c in cases if "\n" not in c[2] and "é" not in c[2]]
for mode in ("sig", "nosig"):                 # end signature on the last frame (M) / none (N, non-final burst)
    cmd = [f"{T}/addr_cli"] + ([] if mode == "sig" else ["nosig"])
    out = subprocess.run(cmd, input=inp.encode("latin-1", "replace"), capture_output=True, check=True).stdout.decode("latin-1").split("\n")
    pos, bad = 0, 0
    for d, s, b in sel:
        cnt = int(out[pos]); pos += 1
        try:
            exp = A.build(d, b, s, sign_last=(mode == "sig"))
        except ValueError:
            exp = None
        if exp is None:
            ok = cnt == -1
        else:
            got = out[pos:pos + cnt]; pos += cnt
            ok = cnt == len(exp) and got == exp
        if not ok:
            bad += 1
            if bad < 5: print("MISMATCH", mode, repr((d, s, b[:30])), cnt, exp and len(exp))
    print(f"addr ({mode}): {len(sel)} cases, {bad} mismatches")
# ---- k5 protocol ----
bad2 = 0
for id_, body in [(0x0527, b""), (0x0514, struct.pack("<I", 1)), (0x051B, struct.pack("<HBBI", 0x0E70, 8, 0, 1)), (0x0850, bytes(range(40)))]:
    c = subprocess.run([f"{T}/k5_cli", "build", f"{id_:x}", body.hex() or "-"], capture_output=True, check=True).stdout.decode().strip()
    if c != K5.build_frame(id_, body).hex(): bad2 += 1; print("build mismatch", hex(id_))
real = "abcd08003e6910e62e9172bfdecadcba"          # reply captured from the radio on 2026-12-09 (RSSI 0, noise 127, glitch 255)
def reply(id_, body):                                # radio->PC frame: payload xor key, two pad bytes, DC BA
    pl = struct.pack("<HH", id_, len(body)) + body
    blob = K5.xor_obf(pl) + b"\xde\xca"
    return b"\xab\xcd" + struct.pack("<H", len(pl)) + blob + b"\xdc\xba"
assert reply(0x0528, bytes.fromhex("00007fff")).hex() == real, "reply builder does not match the real capture"
stream = b""; exp = []
for k in range(300):
    junk = bytes(random.choice([0xB5, 0x05, 0x04, 0x00, 0x20, 0x2D, 0x39, 0xAB, 0xCD, 0xDC, 0xBA, random.randrange(256)]) for _ in range(random.randrange(0, 40)))
    stream += junk
    if random.random() < 0.7:
        body = struct.pack("<HBB", random.randrange(512), random.randrange(128), random.randrange(256))
        stream += reply(0x0528, body); exp.append(body.hex())
res = subprocess.run([f"{T}/k5_cli", "sniff"], input=" ".join(f"{b:02x}" for b in stream).encode(), capture_output=True, check=True).stdout.decode().split("\n")
got = [l.split()[1] for l in res if l.strip() and l.startswith("0528")]
missed = len([e for e in exp if e not in got]); extra = len([g for g in got if g not in exp])
print(f"k5 sniff: {len(exp)} frames in junk, {len(got)} found, {missed} missed, {extra} false; builds ok={bad2 == 0}")
sys.exit(1 if bad or bad2 or extra else 0)
