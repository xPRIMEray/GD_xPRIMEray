"""ASI-CJ1 canonical bytes, f32 encoding, xid1 IDs and domain-tagged digests.

Normative source: SCENE-ID-R0.1 ASI_CANONICAL_BYTES_SPEC.md and IDENTITY_AND_HASH_CONTRACT_R0_1.md
sections 2 and 6. Where this module and the golden bytes disagree, the golden bytes win.

Offline, standard library only. Never imports Godot, never touches the network.
"""
import hashlib
import json
import re
import secrets
import struct
import unicodedata

CONTRACT_REVISION = "SCENE-ID-R0.1"
UNICODE_VERSION = "14.0.0"
MAX_INT = 2 ** 53 - 1


class Refusal(Exception):
    """A fail-closed refusal with a stable code from the R0.1 contract (or an R1 addition)."""

    def __init__(self, code, detail="", rule=None):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.rule = rule


def require_unicode_14():
    """M-02: NFC and Cn are defined against Unicode 14.0.0; refuse on any other database."""
    if unicodedata.unidata_version != UNICODE_VERSION:
        raise Refusal("UNICODE_VERSION_UNSUPPORTED",
                      f"Python unicodedata is {unicodedata.unidata_version}; ASI-CJ1 requires {UNICODE_VERSION}")


# ---------------------------------------------------------------------------
# Parsing (spec section 1)
# ---------------------------------------------------------------------------
_KEY_CHARS = frozenset(chr(c) for c in range(0x21, 0x7F)) - {'"', "\\"}


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Refusal("CJ1_DUPLICATE_KEY", repr(k))
        out[k] = v
    return out


def _bad_number(s):
    raise Refusal("CJ1_NON_INTEGER_NUMBER", s)


def _bad_const(s):
    raise Refusal("CJ1_NON_FINITE_LITERAL", s)


def _int(s):
    if s == "-0":
        raise Refusal("CJ1_NEGATIVE_ZERO_INTEGER", s)
    v = int(s)
    if abs(v) > MAX_INT:
        raise Refusal("CJ1_INTEGER_RANGE", s)
    return v


def cj1_parse(data: bytes):
    """Strict RFC 8259 parse with the ASI-CJ1 input refusals."""
    require_unicode_14()
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("cj1_parse takes bytes")
    if data.startswith(b"\xef\xbb\xbf"):
        raise Refusal("CJ1_BOM")
    try:
        text = bytes(data).decode("utf-8", errors="strict")
    except UnicodeDecodeError as e:
        raise Refusal("CJ1_INVALID_UTF8", str(e))
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_float=_bad_number,
                          parse_int=_int, parse_constant=_bad_const)
    except Refusal:
        raise
    except (json.JSONDecodeError, RecursionError) as e:
        raise Refusal("CJ1_SYNTAX", str(e))


# ---------------------------------------------------------------------------
# Projection (spec section 2)
# ---------------------------------------------------------------------------
def _check_ann(obj, path):
    """_ann.dec / _ann.ord must agree with the values before removal (DECIMAL_BIT_MISMATCH)."""
    ann = obj.get("_ann")
    if not isinstance(ann, dict):
        return
    if "dec" in ann and obj.get("t") == "float":
        if f32(str(ann["dec"])) != obj.get("v"):
            raise Refusal("DECIMAL_BIT_MISMATCH", f"{path}: _ann.dec {ann['dec']!r} != {obj.get('v')}")
    if "dec" in ann and isinstance(ann["dec"], list) and isinstance(obj.get("v"), list):
        got = [f32(str(x)) for x in ann["dec"]]
        if got != obj["v"]:
            raise Refusal("DECIMAL_BIT_MISMATCH", f"{path}: _ann.dec list differs from bits")
    if "ord" in ann and obj.get("t") == "enum":
        from asi_classes import enum_name_for  # late import: tables live there
        if enum_name_for(obj.get("enum"), ann["ord"]) != obj.get("v"):
            raise Refusal("DECIMAL_BIT_MISMATCH", f"{path}: _ann.ord {ann['ord']} does not name {obj.get('v')}")


def cj1_project(v, path="$", nfc_changes=None):
    if isinstance(v, dict):
        _check_ann(v, path)
        out = {}
        for k, x in v.items():
            if k == "" or any(c not in _KEY_CHARS for c in k):
                raise Refusal("CJ1_KEY_CHARSET", f"{path} key {k!r}")
            if k == "_ann":
                continue
            if k.startswith("_"):
                raise Refusal("CJ1_RESERVED_KEY", f"{path}.{k}")
            out[k] = cj1_project(x, f"{path}.{k}", nfc_changes)
        return out
    if isinstance(v, list):
        return [cj1_project(x, f"{path}[{i}]", nfc_changes) for i, x in enumerate(v)]
    if isinstance(v, str):
        for ch in v:
            o = ord(ch)
            if 0xD800 <= o <= 0xDFFF:
                raise Refusal("CJ1_LONE_SURROGATE", path)
            if unicodedata.category(ch) == "Cn":
                raise Refusal("CJ1_UNASSIGNED_CODEPOINT", f"{path} U+{o:04X}")
        n = unicodedata.normalize("NFC", v)
        if n != v and nfc_changes is not None:
            nfc_changes.append(path)
        return n
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        if abs(v) > MAX_INT:
            raise Refusal("CJ1_INTEGER_RANGE", path)
        return v
    raise Refusal("CJ1_UNSUPPORTED_VALUE", f"{path} {type(v).__name__}")


# ---------------------------------------------------------------------------
# Serialization (spec section 3)
# ---------------------------------------------------------------------------
_ESC = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _esc(s):
    return "".join(_ESC.get(c) or (f"\\u{ord(c):04x}" if ord(c) < 0x20 else c) for c in s)


def _ser(v, out):
    if v is None:
        out.append("null")
    elif v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    elif isinstance(v, int):
        out.append(str(v))
    elif isinstance(v, str):
        out.append('"' + _esc(v) + '"')
    elif isinstance(v, list):
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            _ser(x, out)
        out.append("]")
    else:
        out.append("{")
        for i, k in enumerate(sorted(v, key=lambda k: k.encode("ascii"))):
            if i:
                out.append(",")
            out.append('"' + _esc(k) + '":')
            _ser(v[k], out)
        out.append("}")


def cj1(value, nfc_changes=None) -> bytes:
    """Canonical ASI-CJ1 bytes of an in-memory value."""
    require_unicode_14()
    out = []
    _ser(cj1_project(value, "$", nfc_changes), out)
    return "".join(out).encode("utf-8")


def cj1_from_bytes(data: bytes, nfc_changes=None) -> bytes:
    return cj1(cj1_parse(data), nfc_changes)


_LABEL_PATH = re.compile(r"\$\.(entities|instances)\[[0-9]+\]\.label")


def check_authoritative_nfc(value):
    """Authoritative mode: an NFC change anywhere other than a label is CJ1_NFC_CHANGED."""
    changes = []
    cj1(value, changes)
    bad = [p for p in changes if not _LABEL_PATH.fullmatch(p)]
    if bad:
        raise Refusal("CJ1_NFC_CHANGED", ", ".join(bad[:5]))
    return changes


# ---------------------------------------------------------------------------
# Digest framing (spec section 4; contract section 6)
# ---------------------------------------------------------------------------
DIGEST_RE = re.compile(r"(asi1\.[a-z]+(?:\.[a-z]+)*|legacy\.[A-Za-z0-9_.-]+):([0-9a-f]{64})")
FORBIDDEN_R1_PREFIXES = ("asi1.effective.", "legacy.")


def D(domain: str, value) -> str:
    """D(domain, value) = "asi1." domain ":" hex(SHA-256("xprimeray.asi.v1." domain LF CJ1(value)))."""
    if domain.startswith("effective"):
        raise Refusal("DIGEST_DOMAIN_MISMATCH", "asi1.effective.* is reserved for R2 and never emitted by R1")
    pre = ("xprimeray.asi.v1." + domain).encode("ascii") + b"\n" + cj1(value)
    return f"asi1.{domain}:" + hashlib.sha256(pre).hexdigest()


def digest_domain(d: str) -> str:
    m = DIGEST_RE.fullmatch(d or "")
    if not m:
        raise Refusal("DIGEST_DOMAIN_MISMATCH", f"not a domain-tagged digest: {d!r}")
    return m.group(1)


def compare_digests(a: str, b: str) -> bool:
    """Domain-checked equality. Different domains refuse; they are never 'unequal'."""
    da, db = digest_domain(a), digest_domain(b)
    if da != db:
        raise Refusal("DIGEST_DOMAIN_MISMATCH", f"{da} vs {db}")
    return a == b


# ---------------------------------------------------------------------------
# f32 (spec section 5)
# ---------------------------------------------------------------------------
_DEC = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")
_NONFINITE_SPELLINGS = {"nan", "inf", "infinity", "inf_neg"}


def f32(dec: str) -> str:
    """Decimal text -> nearest binary64 -> binary32 (round to nearest even) -> 'f32:xxxxxxxx'."""
    if not isinstance(dec, str) or not _DEC.fullmatch(dec):
        s = dec.strip().lower().lstrip("+-") if isinstance(dec, str) else ""
        raise Refusal("NON_FINITE" if s in _NONFINITE_SPELLINGS else "DECIMAL_SYNTAX", repr(dec))
    try:
        b = struct.pack("<f", float(dec))
    except OverflowError:
        raise Refusal("NON_FINITE", dec)
    bits = struct.unpack("<I", b)[0]
    if bits & 0x7F800000 == 0x7F800000:
        raise Refusal("NON_FINITE", dec)
    return f"f32:{bits:08x}"


F32_RE = re.compile(r"f32:[0-9a-f]{8}")


def check_f32_bits(s: str) -> str:
    if not isinstance(s, str) or not F32_RE.fullmatch(s):
        raise Refusal("DECIMAL_SYNTAX", repr(s))
    if int(s[4:], 16) & 0x7F800000 == 0x7F800000:
        raise Refusal("NON_FINITE", s)
    return s


# ---------------------------------------------------------------------------
# xid1 (contract section 2.1; spec section 6)
# ---------------------------------------------------------------------------
ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
XID_RE = re.compile(r"xid1_[0-7][0-9a-hjkmnp-tv-z]{25}")
PROV_RE = re.compile(r"prov1_[0-9a-f]{32}")


def xid_encode(v: int) -> str:
    if not isinstance(v, int) or not 0 < v < 2 ** 128:
        raise Refusal("XID_RESERVED_ZERO" if v == 0 else "XID_EXCEEDS_128_BITS", repr(v))
    return "xid1_" + "".join(ALPHABET[(v >> (5 * (25 - i))) & 31] for i in range(26))


def xid_decode(s: str) -> int:
    if not isinstance(s, str) or not s.startswith("xid1_"):
        raise Refusal("XID_PREFIX", repr(s))
    body = s[5:]
    if len(body) != 26:
        raise Refusal("XID_LENGTH", s)
    for c in body:
        if c not in ALPHABET:
            raise Refusal("XID_NONCANONICAL_SYMBOL", s)
    if body[0] not in "01234567":
        raise Refusal("XID_EXCEEDS_128_BITS", s)
    v = 0
    for c in body:
        v = v * 32 + ALPHABET.index(c)
    if v == 0:
        raise Refusal("XID_RESERVED_ZERO", s)
    if xid_encode(v) != s:  # unreachable for canonical input; kept as the byte round-trip check
        raise Refusal("XID_NONCANONICAL_SYMBOL", s)
    return v


def mint_xid(rng=secrets) -> str:
    """CSPRNG only (contract 2.1). Never derived from paths, names, UIDs, ObjectDB IDs, time or content."""
    while True:
        v = rng.randbits(128)
        if v:
            return xid_encode(v)


def prov_id(scene_unit_id: str, node_path: str) -> str:
    """Diagnostic-only provisional identity (contract 2.3). Never authoritative."""
    h = hashlib.sha256(scene_unit_id.encode("utf-8") + b"\x00" + node_path.encode("utf-8")).hexdigest()
    return "prov1_" + h[:32]


# ---------------------------------------------------------------------------
# Byte helpers
# ---------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def pretty(obj) -> bytes:
    """On-disk JSON form used by every R0.1 example and every R1 output (LF, sorted keys, 2-space indent)."""
    return (json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
