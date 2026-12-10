"""Schema regression tests for natural-completion clips."""
import unittest
from project_model import ProjectError
from scene_clip_transitions import resolve_transitions, validate_row


class ClipSequences(unittest.TestCase):
    def test_exact_two_modes(self):
        validate_row(dict(object="lever",alternate="raised",onComplete=True))
        validate_row(dict(object="lever",alternate="raised",trigger="switch-area"))

    def test_existing_edge_and_explicit_use_share_the_two_state_dispatcher(self):
        from scene_bindings import build_bindings
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_clip_event_authoring import author

        with TemporaryDirectory() as work:
            proj = author(Path(work) / "p")
            row = dict(object="control", alternate="settled", trigger="switch")
            results = []
            for mode in ("edges", "use-toggle"):
                resolved = resolve_transitions(proj.root, proj.objects,
                    zones=[dict(id="switch", mode=mode)], rows=[row])
                results.append(build_bindings(proj.root, proj.objects, transitions=resolved))
            self.assertEqual(*results)
            for zones in ([], [dict(id="switch", mode="once")]):
                with self.assertRaisesRegex(ProjectError, "edges or use-toggle"):
                    resolve_transitions(proj.root, proj.objects, zones=zones, rows=[row])
            sequence = resolve_transitions(proj.root, proj.objects, zones=[],
                rows=[dict(object="control", alternate="settled", onComplete=True)])
            self.assertEqual(sequence["control"][0], "")

    def test_reject_ambiguous_malformed_rows(self):
        for row in (dict(onComplete=False),dict(onComplete=1),dict(onComplete=True,trigger="edge"),
                    dict(trigger=""),dict(trigger="../edge"),dict(trigger=None),{},dict(onComplete="true"),
                    dict(onComplete=True,object=""),dict(onComplete=True,alternate="../pose")):
            with self.subTest(row=row), self.assertRaises(ProjectError):
                validate_row({"object":"lever","alternate":"raised",**row})


if __name__=="__main__":
    unittest.main()

