"""T-CJ1-1..4, f32, T-ID-1..2, T-DOM-1 (canonical bytes, IDs and digest domains)."""
import ast
import hashlib
import os
import unicodedata
import unittest

from asi_test_support import R01, TOOL, Refusal, load_json, read
import asi_cj1 as c

GOLD = load_json(os.path.join(R01, "ASI_CJ1_GOLDEN_VECTORS.json"))


class TestCJ1(unittest.TestCase):
    def test_unicode_database_is_14(self):
        self.assertEqual(unicodedata.unidata_version, "14.0.0")
        c.require_unicode_14()

    def test_T_CJ1_1_positive_vectors_bytes(self):
        self.assertEqual(len(GOLD["positive"]), 8)
        for v in GOLD["positive"]:
            inp = read(os.path.join(R01, "golden", v["id"] + ".input.json"))
            want = read(os.path.join(R01, "golden", v["id"] + ".canonical.bin"))
            self.assertEqual(inp.hex(), v["input_utf8_hex"], v["id"])
            changes = []
            self.assertEqual(c.cj1_from_bytes(inp, changes), want, v["id"])
            self.assertEqual(want.hex(), v["canonical_utf8_hex"], v["id"])
            self.assertEqual(changes, v["nfc_changed_paths"], v["id"])
            for eq in v["equivalent_inputs"]:
                self.assertEqual(c.cj1_from_bytes(eq.encode("utf-8")), want, (v["id"], eq))

    def test_T_CJ1_2_negative_vectors(self):
        self.assertEqual(len(GOLD["negative"]), 17)
        for v in GOLD["negative"]:
            with self.assertRaises(Refusal) as cm:
                c.cj1_from_bytes(bytes.fromhex(v["input_utf8_hex"]))
            self.assertEqual(cm.exception.code, v["expected_refusal"], v["id"])

    def test_T_CJ1_3_dig01(self):
        d = GOLD["digest"][0]
        self.assertEqual(d["id"], "DIG-01")
        pre = b"xprimeray.asi.v1.resource\n" + c.cj1(d["value"])
        self.assertEqual(pre.hex(), d["preimage_utf8_hex"])
        self.assertEqual(c.D("resource", d["value"]), d["digest"])
        self.assertEqual(d["digest"], "asi1.resource:" + hashlib.sha256(pre).hexdigest())
        self.assertEqual(d["digest"],
                         "asi1.resource:9e751171d618124395d72902e8c1e98f8c1cc816d4cb28133145434864c534a6")

    def test_T_CJ1_4_order_whitespace_escapes_and_nfd(self):
        a = c.cj1_from_bytes(b'{"b":"x\\/y","a":[1, 2]}')
        b = c.cj1_from_bytes(b'{ "a" : [1,2] ,\n "b" : "x/y" }')
        e = c.cj1_from_bytes(b'{"\\u0061":[1,2],"b":"\\u0078/y"}')
        self.assertEqual(a, b)
        self.assertEqual(a, e)
        nfd_value = {"entities": [{"label": "Cafe\u0301"}], "properties": {"s": {"t": "string", "v": "Cafe\u0301"}}}
        with self.assertRaises(Refusal) as cm:
            c.check_authoritative_nfc(nfd_value)
        self.assertEqual(cm.exception.code, "CJ1_NFC_CHANGED")
        self.assertIn("$.properties.s.v", cm.exception.detail)
        self.assertEqual(c.check_authoritative_nfc({"entities": [{"label": "Cafe\u0301"}]}), ["$.entities[0].label"])

    def test_ann_is_checked_before_removal(self):
        ok = {"t": "float", "v": "f32:3fc90fdb", "_ann": {"dec": "1.5707964"}}
        self.assertEqual(c.cj1(ok), b'{"t":"float","v":"f32:3fc90fdb"}')
        with self.assertRaises(Refusal) as cm:
            c.cj1({"t": "float", "v": "f32:3fc90fdb", "_ann": {"dec": "1.5"}})
        self.assertEqual(cm.exception.code, "DECIMAL_BIT_MISMATCH")
        with self.assertRaises(Refusal) as cm:
            c.cj1({"t": "enum", "enum": "BaseMaterial3D.Transparency", "v": "TRANSPARENCY_ALPHA", "_ann": {"ord": 2}})
        self.assertEqual(cm.exception.code, "DECIMAL_BIT_MISMATCH")


class TestF32(unittest.TestCase):
    def test_golden_f32(self):
        self.assertEqual(len(GOLD["f32"]), 19)
        for v in GOLD["f32"]:
            if "bits" in v:
                self.assertEqual(c.f32(v["decimal"]), v["bits"], v["decimal"])
            else:
                with self.assertRaises(Refusal) as cm:
                    c.f32(v["decimal"])
                self.assertEqual(cm.exception.code, v["expected_refusal"], v["decimal"])

    def test_lexical_form_is_ascii_only(self):
        for bad in ("1_0", "\u0661", "1.5\n", " 1", "1e", "--1", "0x10", ""):
            with self.assertRaises(Refusal) as cm:
                c.f32(bad)
            self.assertEqual(cm.exception.code, "DECIMAL_SYNTAX", repr(bad))
        for spelled in ("nan", "-inf", "inf", "INF", "inf_neg"):
            with self.assertRaises(Refusal) as cm:
                c.f32(spelled)
            self.assertEqual(cm.exception.code, "NON_FINITE", spelled)

    def test_negative_zero_and_rounding(self):
        self.assertEqual(c.f32("-0.0"), "f32:80000000")
        self.assertEqual(c.f32("1e-46"), "f32:00000000")       # below half the smallest subnormal
        self.assertEqual(c.f32("3.4028234663852886e38"), "f32:7f7fffff")   # FLT_MAX exactly
        with self.assertRaises(Refusal):
            c.f32("3.4028236e38")                               # rounds to +inf in binary32

    def test_bits_check(self):
        self.assertEqual(c.check_f32_bits("f32:3f800000"), "f32:3f800000")
        for bad in ("f32:7f800000", "f32:ffc00000"):
            with self.assertRaises(Refusal):
                c.check_f32_bits(bad)


class TestXid(unittest.TestCase):
    def test_T_ID_1_golden(self):
        enc = [x for x in GOLD["xid1"] if "xid1" in x]
        ref = [x for x in GOLD["xid1"] if "expected_refusal" in x]
        self.assertEqual((len(enc), len(ref)), (4, 10))
        for x in enc:
            v = int(x["uint128_hex"], 16)
            self.assertEqual(c.xid_encode(v), x["xid1"])
            self.assertEqual(c.xid_decode(x["xid1"]), v)
        for x in ref:
            with self.assertRaises(Refusal) as cm:
                c.xid_decode(x["input"])
            self.assertEqual(cm.exception.code, x["expected_refusal"], x["input"])

    def test_T_ID_2_mint_10000(self):
        ids = [c.mint_xid() for _ in range(10000)]
        self.assertEqual(len(set(ids)), 10000)
        for x in ids:
            self.assertRegex(x, r"^xid1_[0-7][0-9a-hjkmnp-tv-z]{25}$")
            c.xid_decode(x)

    def test_T_ID_2_mint_has_no_derivation_inputs(self):
        """Static review aid: mint_xid takes only a CSPRNG; it reads no path, name, UID, time or content."""
        tree = ast.parse(read(os.path.join(TOOL, "asi_cj1.py")).decode("utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "mint_xid")
        names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
        self.assertEqual([a.arg for a in fn.args.args], ["rng"])
        self.assertEqual(fn.args.defaults[0].id, "secrets")
        self.assertTrue(attrs <= {"randbits"}, attrs)
        self.assertTrue(names <= {"rng", "v", "xid_encode", "secrets", "str"}, names)  # str: return annotation


class TestDigestDomains(unittest.TestCase):
    def test_T_DOM_1_cross_domain_refused_never_unequal(self):
        a = c.D("scene.transport", [])
        b = c.D("scene.contact", [])
        legacy = "legacy.field_source_content.v1:" + "0" * 64
        for x, y in ((a, b), (a, legacy), (legacy, a)):
            with self.assertRaises(Refusal) as cm:
                c.compare_digests(x, y)
            self.assertEqual(cm.exception.code, "DIGEST_DOMAIN_MISMATCH")
        self.assertTrue(c.compare_digests(a, c.D("scene.transport", [])))
        self.assertFalse(c.compare_digests(a, c.D("scene.transport", [["k", {}]])))

    def test_effective_domain_cannot_be_emitted(self):
        with self.assertRaises(Refusal) as cm:
            c.D("effective.transport", {})
        self.assertEqual(cm.exception.code, "DIGEST_DOMAIN_MISMATCH")


if __name__ == "__main__":
    unittest.main()
