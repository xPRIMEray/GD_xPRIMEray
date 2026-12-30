"""Optional DOE-R1B cut sheet: A1 | B | A2 | |B-A1| progress under a banner stating the verdict.

A visual aid only. Grey levels are not measurements; use result.json. It is drawn from the same verified in-memory
snapshot the verdict was computed from, and refuses when that evidence is invalid.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import compare  # noqa: E402
import pilot_contract as contract  # noqa: E402

GAP = 2
BANNERS = {"PASS": "VERDICT: PASS", "INCONCLUSIVE": "VERDICT: INCONCLUSIVE - NOT A PASS"}
# 5x7 glyphs, one row per entry, for the banner characters only.
FONT = {
    "A": (14, 17, 17, 31, 17, 17, 17), "C": (14, 17, 16, 16, 16, 17, 14), "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31), "I": (14, 4, 4, 4, 4, 4, 14), "L": (16, 16, 16, 16, 16, 16, 31),
    "N": (17, 25, 21, 19, 17, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "R": (30, 17, 17, 30, 20, 18, 17), "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4), ":": (0, 4, 4, 0, 4, 4, 0),
    "-": (0, 0, 0, 31, 0, 0, 0), " ": (0,) * 7,
}
CELL, TEXT_ROWS = 6, 9


def png_gray(width: int, height: int, pixels: bytes, text: str = "") -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = b"".join(b"\0" + pixels[y * width:(y + 1) * width] for y in range(height))
    note = chunk(b"tEXt", b"Comment\0" + text.encode("latin-1")) if text else b""
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + note
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def banner(text: str, width: int) -> bytearray:
    """Black text on white, TEXT_ROWS high and `width` wide."""
    out = bytearray(b"\xff" * (width * TEXT_ROWS))
    for column, char in enumerate(text):
        for y, bits in enumerate(FONT[char]):
            for x in range(5):
                if bits & (16 >> x):
                    out[(y + 1) * width + column * CELL + x + 1] = 0
    return out


def sheet(root: Path, manifest: Path, sha: str) -> tuple[int, int, bytes, dict]:
    kept: dict = {}
    result = compare.evaluate(root, manifest, sha, keep=kept)
    if result["verdict"] not in BANNERS or not kept:
        raise ValueError(f"evidence is invalid: {result['reasons']}")
    doc, runs = kept["doc"], kept["runs"]
    width, height = doc["film"]["size"]
    panels = [runs[r]["progress"] for r in contract.ROLES]
    panels.append([abs(b - a) for a, b in zip(runs["A1"]["progress"], runs["B"]["progress"])])
    grey = 255.0 / (doc["treatment"]["long"] + compare.BEYOND_CAP_TOLERANCE)
    text = BANNERS[result["verdict"]]
    base = len(panels) * width + (len(panels) - 1) * GAP
    zoom = max(1, -(-(len(text) * CELL + 1) // base))  # enlarge small films until the banner fits
    total = base * zoom
    out = banner(text, total)
    body = bytearray(b"\xff" * (base * height))
    for index, panel in enumerate(panels):
        left = index * (width + GAP)
        for y in range(height):
            row = panel[y * width:(y + 1) * width]
            body[y * base + left:y * base + left + width] = bytes(min(255, int(v * grey)) for v in row)
    for y in range(height):
        line = bytes(value for value in body[y * base:(y + 1) * base] for _ in range(zoom))
        out += line * zoom
    return total, TEXT_ROWS + height * zoom, bytes(out), result


def write_cutsheet(root: Path, manifest: Path, sha: str, out: Path) -> dict:
    """Write the PNG and `<out>.json`. The verdict is in the pixels, the PNG comment and the sidecar."""
    out = Path(out)
    sidecar = out.with_name(out.name + ".json")
    if out.exists() or sidecar.exists():
        raise ValueError("output already exists")
    width, height, pixels, result = sheet(root, manifest, sha)
    data = png_gray(width, height, pixels, f"{BANNERS[result['verdict']]}; prereg {sha}")
    meta = {"schema": "xprimeray.doe-r1b.cutsheet.v1", "verdict": result["verdict"], "reasons": result["reasons"],
            "prereg_sha256": sha, "png_sha256": hashlib.sha256(data).hexdigest(),
            "panels": ["A1", "B", "A2", "abs(B-A1)"], "measurement_authority": "compare.py result.json"}
    with open(sidecar, "x", encoding="utf-8") as stream:
        stream.write(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    with open(out, "xb") as stream:
        stream.write(data)
    return meta


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        meta = write_cutsheet(Path(args.root), Path(args.manifest), args.manifest_sha256, Path(args.out))
    except Exception as exc:
        print(f"CUTSHEET FAIL: {exc}", file=sys.stderr)
        return 2
    print(f"CUTSHEET {args.out}: {BANNERS[meta['verdict']]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
