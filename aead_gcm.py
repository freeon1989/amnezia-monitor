# -*- coding: utf-8 -*-
"""AES-256-GCM без сторонних пакетов. Пустой AAD, nonce 12 байт, тег 16 байт в конце шифртекста.

Совпадает с javax.crypto AES/GCM/NoPadding и с cryptography AESGCM.
"""
from __future__ import annotations

_S = bytes([
    99, 124, 119, 123, 242, 107, 111, 197, 48, 1, 103, 43, 254, 215, 171, 118,
    202, 130, 201, 125, 250, 89, 71, 240, 173, 212, 162, 175, 156, 164, 114, 192,
    183, 253, 147, 38, 54, 63, 247, 204, 52, 165, 229, 241, 113, 216, 49, 21,
    4, 199, 35, 195, 24, 150, 5, 154, 7, 18, 128, 226, 235, 39, 178, 117,
    9, 131, 44, 26, 27, 110, 90, 160, 82, 59, 214, 179, 41, 227, 47, 132,
    83, 209, 0, 237, 32, 252, 177, 91, 106, 203, 190, 57, 74, 76, 88, 207,
    208, 239, 170, 251, 67, 77, 51, 133, 69, 249, 2, 127, 80, 60, 159, 168,
    81, 163, 64, 143, 146, 157, 56, 245, 188, 182, 218, 33, 16, 255, 243, 210,
    205, 12, 19, 236, 95, 151, 68, 23, 196, 167, 126, 61, 100, 93, 25, 115,
    96, 129, 79, 220, 34, 42, 144, 136, 70, 238, 184, 20, 222, 94, 11, 219,
    224, 50, 58, 10, 73, 6, 36, 92, 194, 211, 172, 98, 145, 149, 228, 121,
    231, 200, 55, 109, 141, 213, 78, 169, 108, 86, 244, 234, 101, 122, 174, 8,
    186, 120, 37, 46, 28, 166, 180, 198, 232, 221, 116, 31, 75, 189, 139, 138,
    112, 62, 181, 102, 72, 3, 246, 14, 97, 53, 87, 185, 134, 193, 29, 158,
    225, 248, 152, 17, 105, 217, 142, 148, 155, 30, 135, 233, 206, 85, 40, 223,
    140, 161, 137, 13, 191, 230, 66, 104, 65, 153, 45, 15, 176, 84, 187, 22,
])
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36)


def _mul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _expand(key: bytes) -> list:
    if len(key) != 32:
        raise ValueError("ключ AES-256 должен быть 32 байта")
    w = [int.from_bytes(key[i:i + 4], "big") for i in range(0, 32, 4)]
    i = 0
    while len(w) < 60:
        t = w[-1]
        if len(w) % 8 == 0:
            t = ((t << 8) | (t >> 24)) & 0xFFFFFFFF
            t = (_S[(t >> 24) & 255] << 24) | (_S[(t >> 16) & 255] << 16) | (_S[(t >> 8) & 255] << 8) | _S[t & 255]
            t ^= _RCON[i] << 24
            i += 1
        elif len(w) % 8 == 4:
            t = (_S[(t >> 24) & 255] << 24) | (_S[(t >> 16) & 255] << 16) | (_S[(t >> 8) & 255] << 8) | _S[t & 255]
        w.append(w[-8] ^ t)
    return w


def _block(block: bytes, w: list) -> bytes:
    s = list(block)
    def add(rnd):
        k = b"".join(w[rnd * 4 + i].to_bytes(4, "big") for i in range(4))
        for i in range(16):
            s[i] ^= k[i]
    add(0)
    for rnd in range(1, 15):
        s = [_S[b] for b in s]
        s = [s[i] for i in (0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11)]
        if rnd != 14:
            t = s[:]
            for c in range(4):
                i = c * 4
                a, b, c0, d = t[i], t[i + 1], t[i + 2], t[i + 3]
                s[i] = _mul(a, 2) ^ _mul(b, 3) ^ c0 ^ d
                s[i + 1] = a ^ _mul(b, 2) ^ _mul(c0, 3) ^ d
                s[i + 2] = a ^ b ^ _mul(c0, 2) ^ _mul(d, 3)
                s[i + 3] = _mul(a, 3) ^ b ^ c0 ^ _mul(d, 2)
        add(rnd)
    return bytes(s)


def _gmul(x: int, y: int) -> int:
    r = 0xE1000000000000000000000000000000
    z = 0
    v = x
    for i in range(128):
        if (y >> (127 - i)) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ r
        else:
            v >>= 1
    return z


def _pad16(data: bytes) -> bytes:
    if not data:
        return b""
    extra = (-len(data)) % 16
    return data + b"\x00" * extra


def _ghash(h: int, data: bytes) -> int:
    y = 0
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        y = _gmul(y ^ int.from_bytes(block, "big"), h)
    return y


def _ctr(w: list, nonce: bytes, data: bytes) -> bytes:
    out = bytearray()
    counter = int.from_bytes(nonce + b"\x00\x00\x00\x02", "big")
    for i in range(0, len(data), 16):
        stream = _block(counter.to_bytes(16, "big"), w)
        chunk = data[i:i + 16]
        out += bytes(a ^ b for a, b in zip(chunk, stream))
        counter += 1
    return bytes(out)


def seal(key: bytes, nonce: bytes, plain: bytes) -> bytes:
    if len(nonce) != 12:
        raise ValueError("nonce должен быть 12 байт")
    w = _expand(key)
    h = int.from_bytes(_block(b"\x00" * 16, w), "big")
    ct = _ctr(w, nonce, plain)
    aad_bits = (0).to_bytes(8, "big")
    ct_bits = (len(ct) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(ct) + aad_bits + ct_bits)
    tag_mask = _block(nonce + b"\x00\x00\x00\x01", w)
    tag = bytes(a ^ b for a, b in zip(s.to_bytes(16, "big"), tag_mask))
    return ct + tag


def open_seal(key: bytes, nonce: bytes, blob: bytes) -> bytes:
    if len(blob) < 16:
        raise ValueError("слишком короткий шифртекст")
    ct, tag = blob[:-16], blob[-16:]
    w = _expand(key)
    h = int.from_bytes(_block(b"\x00" * 16, w), "big")
    aad_bits = (0).to_bytes(8, "big")
    ct_bits = (len(ct) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(ct) + aad_bits + ct_bits)
    tag_mask = _block(nonce + b"\x00\x00\x00\x01", w)
    expect = bytes(a ^ b for a, b in zip(s.to_bytes(16, "big"), tag_mask))
    if len(expect) != len(tag) or any(a != b for a, b in zip(expect, tag)):
        raise ValueError("неверная парольная фраза или файл повреждён")
    return _ctr(w, nonce, ct)
