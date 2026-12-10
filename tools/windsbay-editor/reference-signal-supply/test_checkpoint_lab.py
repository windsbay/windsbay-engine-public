from pathlib import Path
import tempfile
import unittest

from checkpoint_lab import _checkpoint, _receipt, _pin
from project_model import ProjectError


KIT=b"WINDSBAY-SAVE-2 0 0 3.14159274 1.25 -6.5 0.519999981 0 2 1 0 3 1 0 0 0 0 0 0 0 0 0 0\n"
REPORT=b"WINDSBAY-SAVE-2 -2.4000001 0 3.14159274 1.25 -6.5 0.519999981 0 3 1 1 4 1 0 0 0 0 0 0 0 0 0 0\n"


class DisposableCheckpoint(unittest.TestCase):
    def test_existing_native_states_without_format_change(self):
        self.assertEqual(_checkpoint(KIT),2)
        self.assertEqual(_checkpoint(REPORT),3)
        for raw in (KIT.replace(b" 0 0 3.14",b" 0 1 3.14"),KIT.replace(b"1.25",b"nan"),
                    REPORT.replace(b"0 3 1 1",b"0 3 1 0"),REPORT.replace(b"4 1 0 0",b"3 1 0 0"),
                    KIT.replace(b"WIND",b"DEFA"),KIT+b" 0",KIT[:-3]):
            with self.subTest(raw=raw),self.assertRaises(ProjectError):
                _checkpoint(raw)

    def test_receipt_separates_path_and_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            self.assertNotEqual(_receipt(path/"one","a"*64),_receipt(path/"two","a"*64))
            self.assertNotEqual(_receipt(path/"one","a"*64),_receipt(path/"one","b"*64))
        self.assertEqual(_pin("F"*64),"f"*64)
        with self.assertRaises(ProjectError):
            _pin("F"*63)


if __name__=="__main__":
    unittest.main()

