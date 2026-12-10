"""Test the PCM read-only inventory against inert, synthetic import tables."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcm_inventory import pcm_inventory
from test_release_readiness import image


class PcmInventoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.engine = self.root / "engine.exe"
        self.engine.write_bytes(image("d3d11.dll", "mimalloc.dll"))
        self.allocator = self.root / "mimalloc.dll"
        self.allocator.write_bytes(image("mimalloc-redirect.dll"))
        self.redirect = self.root / "mimalloc-redirect.dll"
        self.redirect.write_bytes(image("ntdll.dll"))
        self.viewer = self.root / "windsbay-d3d11-viewer.exe"
        self.viewer.write_bytes(image("d3d11.dll", "vcruntime140.dll"))

    def pins(self, **old_pins):
        selected = {f.name: sha256(f.read_bytes()).hexdigest() for f in (self.allocator, self.redirect)}
        return patch("pcm_inventory.PCM_RELEASE", selected | old_pins)

    def test_exact_static_closure_in_both_tables(self):
        with self.pins():
            one = pcm_inventory(self.engine, self.root, self.viewer)
            self.assertEqual(one, pcm_inventory(self.engine, self.root, self.viewer))
        self.assertEqual(one["applicationEdges"], [["engine.exe", "mimalloc.dll"],
                                                  ["mimalloc.dll", "mimalloc-redirect.dll"]])
        self.assertEqual(one["runtime"]["engine.exe"]["imports"]["delay"], ["mimalloc.dll"])
        self.assertEqual(list(one["optionalTools"]), [self.viewer.name])
        self.assertFalse(one["packagingAuthorized"])
        self.assertFalse(one["releaseEligibilityEvaluated"])

    def test_missing_and_corrupt_required_dll(self):
        self.redirect.unlink()
        with self.assertRaises(FileNotFoundError):
            pcm_inventory(self.engine, self.root)
        self.redirect.write_bytes(b"MZ invalid")
        with self.pins(), self.assertRaisesRegex(ValueError, "mimalloc-redirect.dll"):
            pcm_inventory(self.engine, self.root)

    def test_wrong_allocator_pin(self):
        with self.pins(**{self.allocator.name: "0" * 64}):
            with self.assertRaisesRegex(ValueError, "Unaccounted allocator bytes"):
                pcm_inventory(self.engine, self.root)

    def test_fmod_sibling_and_fmod_delay(self):
        sibling = self.root / "FMODL.DLL"
        sibling.write_bytes(b"not a runtime")
        with self.pins(), self.assertRaisesRegex(ValueError, "mixed with an FMOD DLL"):
            pcm_inventory(self.engine, self.root)
        sibling.unlink()
        self.viewer.write_bytes(image("d3d11.dll", "fmod.dll"))
        with self.pins(), self.assertRaisesRegex(ValueError, "FMOD import.*delay"):
            pcm_inventory(self.engine, self.root, self.viewer)

    def test_legacy_and_unaccounted_deps_fail_closed(self):
        for name, message in (("d3dx9_43.dll", "rejects.*delay imports"),
                              ("unlisted.dll", "Unaccounted PCM PE dependency"),
                              ("api-ms-win-crt-invented-l1-1-0.dll", "Unaccounted PCM PE dependency")):
            with self.subTest(name=name):
                self.viewer.write_bytes(image("d3d11.dll", name))
                with self.pins(), self.assertRaisesRegex(ValueError, message):
                    pcm_inventory(self.engine, self.root, self.viewer)

    def test_incomplete_or_new_edge(self):
        self.allocator.write_bytes(image("ntdll.dll"))
        with self.pins(), self.assertRaisesRegex(ValueError, "Unexpected PCM application closure"):
            pcm_inventory(self.engine, self.root)
