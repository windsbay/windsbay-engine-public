"""Schema regression tests for natural-completion clips."""
import unittest
from project_model import ProjectError
from scene_clip_transitions import validate_row


class ClipSequences(unittest.TestCase):
    def test_exact_two_modes(self):
        validate_row(dict(object="lever",alternate="raised",onComplete=True))
        validate_row(dict(object="lever",alternate="raised",trigger="switch-area"))

    def test_reject_ambiguous_malformed_rows(self):
        for row in (dict(onComplete=False),dict(onComplete=1),dict(onComplete=True,trigger="edge"),
                    dict(trigger=""),dict(trigger="../edge"),dict(trigger=None),{},dict(onComplete="true"),
                    dict(onComplete=True,object=""),dict(onComplete=True,alternate="../pose")):
            with self.subTest(row=row), self.assertRaises(ProjectError):
                validate_row({"object":"lever","alternate":"raised",**row})


if __name__=="__main__":
    unittest.main()

