"""Bounded synthetic PE fixtures exercise the release guard, never loaded."""
from pathlib import Path
from struct import pack_into
import tempfile
import unittest

from release_readiness import release_check
from runtime_imports import audit_runtime_member


def image(ordinary=None, delay=None):
    raw = bytearray(0x600)
    pe, opt, optsize, headers = 0x80, 0x98, 240, 0x200
    raw[:2] = b"MZ"
    pack_into("<I", raw, 60, pe)
    raw[pe:pe+4] = b"PE\0\0"
    pack_into("<HHIIIHH", raw, pe+4, 0x8664, 1, 0, 0, 0, optsize, 0)
    pack_into("<H", raw, opt, 0x20b)
    pack_into("<Q", raw, opt+24, 0x140000000)
    pack_into("<I", raw, opt+60, headers)
    pack_into("<I", raw, opt+108, 16)
    pack_into("<IIII", raw, opt+optsize+8, 0x400, 0x1000, 0x400, headers)
    for index, name, stride, rva in ((1, ordinary, 20, 0x1000), (13, delay, 32, 0x1080)):
        if not name:
            continue
        pack_into("<II", raw, opt+112+8*index, rva, stride*2)
        row = headers + rva-0x1000
        target = rva+0x40
        if index == 1:
            pack_into("<I", raw, row+12, target)
        else:
            pack_into("<II", raw, row, 1, target)
        raw[row+0x40:row+0x40+len(name)] = name.encode("ascii")
    return bytes(raw)


class ReadinessTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.launcher = self.root / "stock.ps1"
        self.launcher.write_bytes(b"# inert fixture")
        for name in ("engine.exe", "fmod.dll", "mimalloc.dll", "mimalloc-redirect.dll"):
            (self.root/name).write_bytes(image("d3d11.dll", "fmod.dll") if name == "engine.exe" else image())

    def test_receipt_has_both_directories_and_no_driver_claim(self):
        tool = self.root/"viewer.exe"
        tool.write_bytes(image("d3d11.dll", "d3dcompiler_47.dll"))
        report = release_check(self.root, self.launcher, [tool])
        self.assertEqual(report, release_check(self.root, self.launcher, [tool]))
        self.assertEqual(report["runtimeMode"], "fmod")
        self.assertFalse(report["driverVerified"])
        self.assertEqual(report["tools"][tool.name]["imports"],
                         {"ordinary":["d3d11.dll"],"delay":["d3dcompiler_47.dll"]})

    def test_missing_and_corrupt_required_dlls(self):
        target = self.root/"mimalloc.dll"
        target.unlink()
        with self.assertRaises(FileNotFoundError):
            release_check(self.root, self.launcher)
        target.write_bytes(b"MZ broken")
        with self.assertRaisesRegex(ValueError, "mimalloc.dll"):
            release_check(self.root, self.launcher)

    def test_ordinary_runtime_and_all_relevant_delay_imports(self):
        target = self.root/"mimalloc-redirect.dll"
        target.write_bytes(image("DDRAW.DLL"))
        with self.assertRaisesRegex(ValueError, "ordinary imports: ddraw.dll"):
            release_check(self.root, self.launcher)
        target.write_bytes(image())
        tool = self.root/"viewer.exe"
        for name in ("d3d9.dll", "d3dx9.dll", "d3dx9_43.dll", "ddraw.dll"):
            with self.subTest(name=name):
                tool.write_bytes(image("d3d11.dll", name))
                with self.assertRaisesRegex(ValueError, "delay imports: "+name):
                    release_check(self.root, self.launcher, [tool])

    def test_directx11_import_required_on_engine(self):
        engine = self.root/"engine.exe"
        engine.write_bytes(image("kernel32.dll", "fmod.dll"))
        with self.assertRaisesRegex(ValueError, "requires a d3d11.dll import"):
            audit_runtime_member(engine, engine=True)

    def test_duplicate_or_missing_tool(self):
        tool = self.root/"viewer.exe"
        with self.assertRaises(FileNotFoundError):
            release_check(self.root, self.launcher, [tool])
        tool.write_bytes(image())
        with self.assertRaisesRegex(ValueError, "Duplicate PE tool basename"):
            release_check(self.root, self.launcher, [tool, tool])
