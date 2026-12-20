"""Adversarial tests: the all-node K3 comparator must see shifts that the scientific-group K3 cannot."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compare_checkpoint_ids as cmp  # noqa: E402

W = "/root/SuspendedPortalGalleryWorld"
PATHS = [W + "/DecorativeFieldRings", W + "/TransportChamberPlayer", W + "/TransportChamberPlayer/Head/PlayerCamera",
         W + "/RayBeamRenderer", W + "/GrinFilmCamera", W + "/FilmController", W + "/CanvasLayer", W + "/CanvasLayer/HUDRoot"]


def doc():
    return {"checkpoints": [{"label": "gallery", "nodes": [[p, 1000 + 8 * i] for i, p in enumerate(PATHS)]}]}


class T(unittest.TestCase):
    def test_equal_passes(self):
        self.assertTrue(cmp.compare(doc(), doc())["pass"])

    def test_each_downstream_node_shift_fails(self):
        for target in ("TransportChamberPlayer", "PlayerCamera", "RayBeamRenderer", "GrinFilmCamera",
                       "FilmController", "CanvasLayer", "DecorativeFieldRings"):
            c = doc()
            for row in c["checkpoints"][0]["nodes"]:
                if row[0].endswith(target):
                    row[1] += 117440512
            r = cmp.compare(doc(), c)
            self.assertFalse(r["pass"], target)
            self.assertEqual(r["shifted"], 1, target)

    def test_late_shift_of_everything_after_rings_fails(self):
        c = doc()
        for row in c["checkpoints"][0]["nodes"][1:]:
            row[1] += 117440512
        self.assertEqual(cmp.compare(doc(), c)["shifted"], len(PATHS) - 1)

    def test_candidate_only_hud_allowed_other_not(self):
        c = doc()
        c["checkpoints"][0]["nodes"].append([W + "/CanvasLayer/HUDRoot/OpticalWorkbenchHud", 9])
        self.assertTrue(cmp.compare(doc(), c)["pass"])
        c["checkpoints"][0]["nodes"].append([W + "/Stray", 10])
        self.assertFalse(cmp.compare(doc(), c)["pass"])

    def test_baseline_only_and_label_mismatch_fail(self):
        c = doc()
        c["checkpoints"][0]["nodes"].pop()
        self.assertFalse(cmp.compare(doc(), c)["pass"])
        c = copy.deepcopy(doc())
        c["checkpoints"][0]["label"] = "other"
        self.assertFalse(cmp.compare(doc(), c)["pass"])


if __name__ == "__main__":
    unittest.main()
