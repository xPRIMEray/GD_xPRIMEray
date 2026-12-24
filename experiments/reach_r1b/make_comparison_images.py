"""
Generate visual comparison assets for REACH-R1B three-rung analysis.
Outputs: newly-visible masks for ref->inter and inter->ext transitions,
plus a side-by-side composite of all three film PNGs.

Usage:
  python -I make_comparison_images.py <pilot1_dir> <inter1_dir> <out_dir>
"""
import sys, json, hashlib, struct, argparse
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_capture import comparison_identity, verify_rung

# Minimal PNG writer (no external deps, only zlib from stdlib)
import zlib, struct as _struct

BACKDROP_CODE = 15
DOT_CODES = set(range(0, 15))


def read_u32_array(path, n):
    data = Path(path).read_bytes()
    if len(data) != n * 4:
        raise ValueError(f"{path}: byte length {len(data)} != {n * 4}")
    return tuple(v[0] for v in struct.iter_unpack('<I', data))


def png_from_rgb(w, h, rgb_bytes):
    """Encode w×h RGB pixel data as a minimal PNG."""
    def chunk(tag, data):
        c = _struct.pack('>I', len(data)) + tag + data
        c += _struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        return c
    raw = b''
    for y in range(h):
        raw += b'\x00' + rgb_bytes[y*w*3:(y+1)*w*3]
    compressed = zlib.compress(raw, 9)
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', _struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
        + chunk(b'IDAT', compressed)
        + chunk(b'IEND', b'')
    )


def classify(target_byte, cc_val):
    if cc_val > 0:
        if target_byte in DOT_CODES: return 'dot_contact'
        if target_byte == BACKDROP_CODE: return 'backdrop_contact'
    if target_byte == 255: return 'no_hit'
    if target_byte == BACKDROP_CODE: return 'backdrop_bg'
    if target_byte in DOT_CODES: return 'dot_bg'
    return 'other'


def load_cap(cap_dir):
    cap_dir = Path(cap_dir)
    meta = verify_rung(cap_dir)
    fw, fh = meta['film_size']
    n = fw * fh
    target = (cap_dir / 'film_hit_target.bin').read_bytes()
    cc = read_u32_array(cap_dir / 'portable' / 'contact_counts.bin', n)
    cls = [classify(target[i], cc[i]) for i in range(n)]
    return fw, fh, cls, meta


# Color map (R, G, B)
CLASS_COLOR = {
    'dot_contact':      (255, 200, 0),    # yellow
    'backdrop_contact': (0, 180, 255),    # cyan
    'backdrop_bg':      (100, 100, 180),  # muted blue
    'dot_bg':           (200, 150, 0),    # muted yellow
    'no_hit':           (20, 20, 20),     # near-black
    'other':            (255, 0, 255),    # magenta (unexpected)
}

# Newly gained = had no contact before, has contact now
GAINED_COLOR = {
    'dot_contact':      (255, 220, 0),    # bright yellow
    'backdrop_contact': (0, 220, 255),    # bright cyan
}
LOST_COLOR = (255, 60, 60)              # red
UNCHANGED_HIT_COLOR = (120, 120, 120)   # grey
UNCHANGED_NOHIT_COLOR = (20, 20, 20)    # near-black


def transition_mask(cls_a, cls_b, fw, fh):
    """RGB mask showing gained/lost/unchanged per-pixel contact classification."""
    n = fw * fh
    px = bytearray(n * 3)
    for i in range(n):
        a, b = cls_a[i], cls_b[i]
        a_hit = a in ('dot_contact', 'backdrop_contact')
        b_hit = b in ('dot_contact', 'backdrop_contact')
        if b_hit and not a_hit:
            r, g, bv = GAINED_COLOR.get(b, (200, 200, 0))
        elif a_hit and not b_hit:
            r, g, bv = LOST_COLOR
        elif a_hit and b_hit:
            r, g, bv = UNCHANGED_HIT_COLOR
        else:
            r, g, bv = UNCHANGED_NOHIT_COLOR
        px[i*3], px[i*3+1], px[i*3+2] = r, g, bv
    return bytes(px)


def classification_map(cls_list, fw, fh):
    n = fw * fh
    px = bytearray(n * 3)
    for i in range(n):
        r, g, b = CLASS_COLOR.get(cls_list[i], (255, 0, 255))
        px[i*3], px[i*3+1], px[i*3+2] = r, g, b
    return bytes(px)


def composite_three(imgs_rgb, fw, fh, gap=4):
    """Stitch three fw×fh RGB images side by side with a gap."""
    total_w = fw * 3 + gap * 2
    out = bytearray(total_w * fh * 3)
    for idx, img in enumerate(imgs_rgb):
        ox = idx * (fw + gap)
        for y in range(fh):
            src = y * fw * 3
            dst = y * total_w * 3 + ox * 3
            out[dst:dst + fw*3] = img[src:src + fw*3]
    return bytes(out), total_w, fh


def main():
    p = argparse.ArgumentParser()
    p.add_argument('pilot1_dir')
    p.add_argument('inter1_dir')
    p.add_argument('out_dir')
    args = p.parse_args()

    pilot = Path(args.pilot1_dir)
    inter = Path(args.inter1_dir)
    out = Path(args.out_dir)
    if out.exists():
        raise ValueError(f"output already exists: {out}")

    ref_cap  = pilot / 'reference'    / 'cap'
    int_cap  = inter / 'intermediate' / 'cap'
    ext_cap  = pilot / 'extended'     / 'cap'

    fw_r, fh_r, cls_ref, meta_ref = load_cap(ref_cap)
    fw_i, fh_i, cls_int, meta_int = load_cap(int_cap)
    fw_e, fh_e, cls_ext, meta_ext = load_cap(ext_cap)

    if not (fw_r == fw_i == fw_e and fh_r == fh_i == fh_e):
        raise ValueError("film size mismatch")
    identities = {comparison_identity(m) for m in (meta_ref, meta_int, meta_ext)}
    if len(identities) != 1:
        raise ValueError("captures do not share commit, source fingerprint, DLL, scene and film size")
    fw, fh = fw_r, fh_r
    out.mkdir(parents=True)

    # Classification maps
    for label, cls in [('reference', cls_ref), ('intermediate', cls_int), ('extended', cls_ext)]:
        rgb = classification_map(cls, fw, fh)
        (out / f'{label}_class_map.png').write_bytes(png_from_rgb(fw, fh, rgb))
        print(f'wrote {label}_class_map.png')

    # Transition masks
    rgb_ri = transition_mask(cls_ref, cls_int, fw, fh)
    (out / 'mask_ref_to_inter.png').write_bytes(png_from_rgb(fw, fh, rgb_ri))
    print('wrote mask_ref_to_inter.png')

    rgb_ie = transition_mask(cls_int, cls_ext, fw, fh)
    (out / 'mask_inter_to_ext.png').write_bytes(png_from_rgb(fw, fh, rgb_ie))
    print('wrote mask_inter_to_ext.png')

    rgb_re = transition_mask(cls_ref, cls_ext, fw, fh)
    (out / 'mask_ref_to_ext.png').write_bytes(png_from_rgb(fw, fh, rgb_re))
    print('wrote mask_ref_to_ext.png')

    # Side-by-side composite of classification maps
    maps = [
        classification_map(cls_ref, fw, fh),
        classification_map(cls_int, fw, fh),
        classification_map(cls_ext, fw, fh),
    ]
    comp_rgb, comp_w, comp_h = composite_three(maps, fw, fh)
    (out / 'composite_three_rungs.png').write_bytes(png_from_rgb(comp_w, comp_h, comp_rgb))
    print(f'wrote composite_three_rungs.png  ({comp_w}x{comp_h})')

    # Film composite (copy actual film PNGs if present, else note)
    film_ref  = ref_cap / 'film.png'
    film_int  = int_cap / 'film.png'
    film_ext  = ext_cap / 'film.png'
    if film_ref.exists() and film_int.exists() and film_ext.exists():
        # We can't composite arbitrary PNGs without a decoder; just copy individually
        import shutil
        shutil.copy2(film_ref, out / 'film_reference.png')
        shutil.copy2(film_int, out / 'film_intermediate.png')
        shutil.copy2(film_ext, out / 'film_extended.png')
        print('copied three film PNGs')

    provenance = {
        'authority': 'diagnostic-only',
        'film_size': [fw, fh],
        'captures': {},
    }
    # Bind the rendered assets to all three capture identities.
    for label, cap in [('reference', ref_cap), ('intermediate', int_cap), ('extended', ext_cap)]:
        meta = verify_rung(cap)
        provenance['captures'][label] = {
            'commit': meta['engine_commit'],
            'source_fingerprint_sha256': meta['source_fingerprint_sha256'],
            'authored_diff_sha256': meta['authored_diff_sha256'],
            'dll_sha256': meta['dll_sha256'],
            'scene_path': meta['scene_path'],
            'formal_generation': meta['formal']['generation'],
            'query_dataset_sha256': meta['formal']['query_dataset_sha256'],
        }
    (out / 'PROVENANCE.json').write_text(json.dumps(provenance, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    lines = []
    for path in sorted(p for p in out.iterdir() if p.is_file() and p.name != 'SHA256SUMS.txt'):
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")
    (out / 'SHA256SUMS.txt').write_text('\n'.join(lines) + '\n', encoding='ascii')

    print('REACH_R1B_IMAGES PASS authority=diagnostic-only')


if __name__ == '__main__':
    main()
