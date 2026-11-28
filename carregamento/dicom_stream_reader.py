# -*- coding: utf-8 -*-
"""
Leitor streaming DICOM PS3.5 de baixo overhead (`DicomFastReader`) e decodificadores
primitivos Little Endian (Explicit & Implicit VR, `seek()` em blocos privados grandes
e suporte completo a sequências `SQ`/`UN` de comprimento indefinido `0xFFFFFFFF`).
"""
from __future__ import annotations

import struct
from typing import BinaryIO, Optional, Tuple

from carregamento.mr_dtype_rescale import UNCOMPRESSED_LE_TRANSFER_SYNTAXES
from carregamento.mr_series_split import _parse_float_bruto

INITIAL_READ_BYTES: int = 16384
REFILL_BYTES: int = 16384
MAX_ELEMENTS: int = 65536
UNDEF_LEN: int = 0xFFFFFFFF

LONG_VRS = frozenset({
    b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UN", b"UR", b"UT", b"UV",
})


class DicomFastReader:
    """Leitor streaming com buffer pequeno + `seek()` para pular blocos privados sem copiá-los."""

    __slots__ = ("_f", "_buf", "_pos", "_eof", "_steps")

    def __init__(self, f: BinaryIO) -> None:
        self._f = f
        self._buf: bytes = f.read(INITIAL_READ_BYTES)
        self._pos: int = 0
        self._eof: bool = len(self._buf) < INITIAL_READ_BYTES
        self._steps: int = 0

    def ensure(self, n: int) -> bool:
        avail = len(self._buf) - self._pos
        if avail >= n:
            return True
        if self._eof:
            return False
        need = max(REFILL_BYTES, n - avail)
        chunk = self._f.read(need)
        if not chunk:
            self._eof = True
            return False
        if len(chunk) < need:
            self._eof = True
        self._buf = self._buf[self._pos :] + chunk
        self._pos = 0
        return len(self._buf) >= n

    def read_bytes(self, n: int) -> Optional[bytes]:
        if n == 0:
            return b""
        if not self.ensure(n):
            return None
        end = self._pos + n
        out = self._buf[self._pos : end]
        self._pos = end
        return out

    def skip(self, n: int) -> bool:
        if n <= 0:
            return True
        avail = len(self._buf) - self._pos
        if n <= avail:
            self._pos += n
            return True
        if self._eof:
            return False
        self._f.seek(n - avail, 1)
        self._buf = b""
        self._pos = 0
        return True

    def read_into_buffer(self, dst_mv: memoryview, nbytes: int) -> bool:
        """Transfere exatamente `nbytes` (usando sobra do buffer + `f.readinto` sem `seek`)."""
        written = 0
        avail = len(self._buf) - self._pos
        if avail > 0:
            take = min(avail, nbytes)
            dst_mv[0:take] = self._buf[self._pos : self._pos + take]
            self._pos += take
            written = take
        while written < nbytes:
            got = self._f.readinto(dst_mv[written:nbytes])  # type: ignore[attr-defined]
            if not got:
                return False
            written += int(got)
        return True

    def read_element_header(self, is_implicit: bool) -> Optional[Tuple[int, int, bytes, int]]:
        self._steps += 1
        if self._steps > MAX_ELEMENTS or not self.ensure(8):
            return None
        g, e = struct.unpack_from("<HH", self._buf, self._pos)
        if is_implicit or g == 0xFFFE:
            ln = struct.unpack_from("<I", self._buf, self._pos + 4)[0]
            self._pos += 8
            return g, e, b"", ln
        vr = self._buf[self._pos + 4 : self._pos + 6]
        if not (65 <= vr[0] <= 90 and 65 <= vr[1] <= 90):
            return None
        if vr in LONG_VRS:
            if not self.ensure(12):
                return None
            ln = struct.unpack_from("<I", self._buf, self._pos + 8)[0]
            self._pos += 12
        else:
            ln = struct.unpack_from("<H", self._buf, self._pos + 6)[0]
            self._pos += 8
        return g, e, vr, ln

    def skip_undefined_sequence(self, is_implicit: bool) -> bool:
        """Pula sequência DICOM PS3.5 de comprimento indefinido (`0xFFFFFFFF`) incluindo aninhamento."""
        while True:
            hdr = self.read_element_header(is_implicit=True)
            if hdr is None:
                return False
            g, e, _vr, ln = hdr
            if g == 0xFFFE and e == 0xE0DD:
                return True
            if g == 0xFFFE and e == 0xE000:
                if ln != UNDEF_LEN:
                    if not self.skip(ln):
                        return False
                elif not self._skip_undefined_item(is_implicit):
                    return False
            else:
                return False

    def _skip_undefined_item(self, is_implicit: bool) -> bool:
        while True:
            hdr = self.read_element_header(is_implicit=is_implicit)
            if hdr is None:
                return False
            g, e, vr, ln = hdr
            if g == 0xFFFE and e == 0xE00D:
                return True
            if ln == UNDEF_LEN:
                if not self.skip_undefined_sequence(is_implicit or vr == b"UN"):
                    return False
            elif not self.skip(ln):
                return False

    def parse_preamble_and_meta(self) -> Optional[Tuple[str, bool, bool]]:
        """Valida `DICM` e lê `(tsuid, is_implicit_vr, is_uncompressed_le)` do Grupo `0x0002`."""
        if not self.ensure(132) or self._buf[128:132] != b"DICM":
            return None
        self._pos = 132
        tsuid = ""
        while self.ensure(4):
            g = struct.unpack_from("<H", self._buf, self._pos)[0]
            if g != 0x0002:
                break
            hdr = self.read_element_header(is_implicit=False)
            if hdr is None:
                return None
            _g, e, _vr, ln = hdr
            if ln == UNDEF_LEN:
                return None
            if e == 0x0010:
                raw_ts = self.read_bytes(ln)
                if raw_ts is None:
                    return None
                tsuid = raw_ts.decode("ascii", errors="ignore").strip("\x00 ")
            elif not self.skip(ln):
                return None
        if tsuid in ("1.2.840.10008.1.2.2", "1.2.840.10008.1.2.1.99"):
            return None
        is_implicit = tsuid == "1.2.840.10008.1.2"
        is_uncomp_le = (not tsuid) or (tsuid in UNCOMPRESSED_LE_TRANSFER_SYNTAXES)
        return tsuid, is_implicit, is_uncomp_le


def dec_str(raw: Optional[bytes], codec: str = "latin-1") -> str:
    return raw.decode(codec, errors="replace").strip("\x00 ") if raw else ""


def dec_us_or_int(raw: Optional[bytes], vr: bytes, default: int = 0) -> int:
    if not raw:
        return default
    if vr == b"US" or (vr == b"" and len(raw) == 2):
        return int(struct.unpack("<H", raw[:2])[0]) if len(raw) >= 2 else default
    if vr == b"SS" and len(raw) >= 2:
        return int(struct.unpack("<h", raw[:2])[0])
    if vr == b"UL" and len(raw) >= 4:
        return int(struct.unpack("<I", raw[:4])[0])
    if vr == b"SL" and len(raw) >= 4:
        return int(struct.unpack("<i", raw[:4])[0])
    txt = raw.decode("ascii", errors="ignore").strip("\x00 ")
    if not txt:
        return default
    try:
        return int(txt.split("\\", 1)[0].strip())
    except ValueError:
        return default


def dec_num(raw: Optional[bytes], vr: bytes, *, prefer_int: bool = False, prefer_float: bool = False) -> Optional[float]:
    if not raw:
        return None
    if vr == b"FD" and len(raw) >= 8:
        return float(struct.unpack("<d", raw[:8])[0])
    if vr == b"FL" and len(raw) >= 4:
        return float(struct.unpack("<f", raw[:4])[0])
    if vr == b"SL" and len(raw) >= 4:
        return float(struct.unpack("<i", raw[:4])[0])
    if vr == b"UL" and len(raw) >= 4:
        return float(struct.unpack("<I", raw[:4])[0])
    if vr == b"SS" and len(raw) >= 2:
        return float(struct.unpack("<h", raw[:2])[0])
    if vr == b"US" and len(raw) >= 2:
        return float(struct.unpack("<H", raw[:2])[0])
    return _parse_float_bruto(raw, prefer_int_le=prefer_int, prefer_float_le=prefer_float)
