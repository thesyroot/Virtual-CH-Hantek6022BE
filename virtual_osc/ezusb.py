"""Cypress FX2LP firmware upload (port of usb/ezusb.cpp, single-stage RAM load only)."""
from . import protocol as P

CPUCS = 0xE600
CHUNK = 64  # max control write size used by OpenHantek


def parse_hex(text):
    """Intel HEX -> list of (address, bytes). Validates checksums."""
    out, base = [], 0
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if line[0] != ":":
            raise ValueError(f"line {n}: missing ':'")
        raw = bytes.fromhex(line[1:])
        if len(raw) < 5 or len(raw) != raw[0] + 5 or sum(raw) & 0xFF:
            raise ValueError(f"line {n}: bad length or checksum")
        size, addr, kind, data = raw[0], int.from_bytes(raw[1:3], "big"), raw[3], raw[4:4 + raw[0]]
        if kind == 0:
            out.append((base + addr, data))
        elif kind == 1:
            break
        elif kind == 4:
            base = int.from_bytes(data, "big") << 16
        elif kind == 2:
            base = int.from_bytes(data, "big") << 4
    return out


def _internal(addr, size):
    # FX2LP on-chip RAM reachable with request 0xA0
    end = addr + size
    return end <= 0x4000 or (addr >= 0xE000 and end <= 0xE200)


def upload(dev, hex_text):
    """Halt the 8051, write every record to RAM, release reset. dev is a pyusb Device."""
    records = parse_hex(hex_text)
    bad = [a for a, d in records if not _internal(a, len(d))]
    if bad:
        raise ValueError(f"firmware writes external RAM at 0x{bad[0]:04X}; needs a 2-stage loader")
    dev.ctrl_transfer(P.REQ_OUT, P.CTRL_INTERNAL, CPUCS, 0, b"\x01", 1000)
    for addr, data in records:
        for i in range(0, len(data), CHUNK):
            dev.ctrl_transfer(P.REQ_OUT, P.CTRL_INTERNAL, addr + i, 0, data[i:i + CHUNK], 1000)
    dev.ctrl_transfer(P.REQ_OUT, P.CTRL_INTERNAL, CPUCS, 0, b"\x00", 1000)
