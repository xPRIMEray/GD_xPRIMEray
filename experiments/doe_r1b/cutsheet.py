"""Optional DOE-R1B cut sheet: A1 | B | A2 | |B-A1| progress, drawn from verified binary planes.

A visual aid only. Grey levels are not measurements; use result.json. Refuses unless the pilot verifies.
"""
from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import compare  # noqa: E402
import pilot_contract as contract  # noqa: E402

GAP = 2


def png_gray(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = b"".join(b"\0" + pixels[y * width:(y + 1) * width] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def sheet(root: Path, manifest: Path, sha: str) -> tuple[int, int, bytes]:
    result = compare.evaluate(root, manifest, sha)
    if result["verdict"] == "INVALID":
        raise ValueError(f"evidence is invalid: {result['reasons']}")
    doc, settings = contract.load_manifest(manifest, sha)
    runs = {r: compare.load_run(Path(root).resolve(), doc, settings, sha, i) for i, r in enumerate(contract.ROLES)}
    width, height = doc["film"]["size"]
    panels = [runs[r]["progress"] for r in contract.ROLES]
    panels.append([abs(b - a) for a, b in zip(runs["A1"]["progress"], runs["B"]["progress"])])
    scale = 255.0 / (doc["treatment"]["long"] + compare.BEYOND_CAP_TOLERANCE)
    total = len(panels) * width + (len(panels) - 1) * GAP
    out = bytearray(b"\xff" * (total * height))
    for index, panel in enumerate(panels):
        left = index * (width + GAP)
        for y in range(height):
            row = panel[y * width:(y + 1) * width]
            out[y * total + left:y * total + left + width] = bytes(min(255, int(v * scale)) for v in row)
    return total, height, bytes(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        data = png_gray(*sheet(Path(args.root), Path(args.manifest), args.manifest_sha256))
        with open(args.out, "xb") as stream:
            stream.write(data)
    except Exception as exc:
        print(f"CUTSHEET FAIL: {exc}", file=sys.stderr)
        return 2
    print(f"CUTSHEET {args.out}: panels A1 | B | A2 | abs(B-A1), black 0, white long cap")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
