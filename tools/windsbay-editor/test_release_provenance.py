"""End-to-end verifier tests on inert ZIP members and locally pinned evidence."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from pcm_export_policy import PCM_GUARD_MARKER
from project_export import _CORE_NAME, _GUARD_MARKER
from release_provenance import _LINKED, _ROLES, release_provenance
from test_release_readiness import image
from verify_export import verify_export


def encode(value):
    return json.dumps(value, sort_keys=True, indent=2).encode("ascii")


def digest(raw):
    return sha256(raw).hexdigest()


class ReleaseProvenanceTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "sample.zip"
        self.path = self.root / "contract.json"
        self.core = b"# inert fixture, do not launch\n"
        self.runtime = {
            "engine.exe": image("d3d11.dll", "mimalloc.dll"),
            "mimalloc.dll": image("ntdll.dll", "mimalloc-redirect.dll"),
            "mimalloc-redirect.dll": image("kernel32.dll"),
        }
        self.rp = {name: digest(raw) for name,raw in self.runtime.items()}
        for name,value in (("pcm_export_policy.PCM_RELEASE", self.rp),
                           ("verify_export.PCM_CORE_SHA", digest(self.core))):
            handle=patch(name,value)
            handle.start();self.addCleanup(handle.stop)
        self.payload = {
            **{"Release/"+name: data for name,data in self.runtime.items()},
            "Start WindsBay Project.ps1": _GUARD_MARKER+b"\n"+PCM_GUARD_MARKER+b"\n",
            _CORE_NAME: self.core,
            "README.txt": b"inert fixture",
            "project/engine.ini": b"run=editor_scene.c\n",
            "project/program/editor_scene.c": b"void Main() {}",
            "project/windsbay.project.json": encode({"schemaVersion":1,"scriptApiVersion":1,
                "id":"review-check","entry":"editor_scene.c","diagnosticEntry":"editor_scene.c","requiredResources":[]}),
        }
        bundled={}
        for name in _ROLES:
            notice="LICENSE.txt" if name=="windsbay-storm" else "notices/"+name+".txt"
            self.payload[notice]=f"Synthetic evidence-only notice for {name}; not a license.\n".encode()
            source=f"{name}-source.txt"
            raw=f"Source-evidence policy fixture for {name}; not actual source correspondence.\n".encode()
            (self.root/source).write_bytes(raw)
            bundled[name]={"notices":{notice:digest(self.payload[notice])},
                           "sourceEvidence":{"file":source,"sha256":digest(raw),"revision":"synthetic-v1"}}
        self.link_receipt={"engineSha256":self.rp["engine.exe"],"inputs":_LINKED.copy()}
        self.doc={"provenanceSchemaVersion":1,"archiveSha256":"", "runtime":self.rp.copy(),
                  "linkEvidence":self.bind_link(),"components":bundled}
        self.seal_archive()

    def bind_link(self):
        raw=encode(self.link_receipt)
        (self.root/"links.json").write_bytes(raw)
        return {"file":"links.json","sha256":digest(raw)}

    def seal_archive(self, *, canonical=True):
        records={name:{"size":len(data),"sha256":digest(data)} for name,data in self.payload.items()}
        body=encode({"schemaVersion":1,"files":records})
        sums="".join(f"{item['sha256']}  {name}\n" for name,item in sorted(records.items()))
        sums+=f"{digest(body)}  export-manifest.json\n"
        dirs=set()
        for name in self.payload:
            path=Path(name)
            dirs.update(p.as_posix()+"/" for p in path.parents if p!=Path("."))
        with zipfile.ZipFile(self.archive,"w",compression=zipfile.ZIP_STORED) as z:
            for name in sorted(dirs): z.writestr(name,b"")
            for name,data in self.payload.items(): z.writestr(name,data)
            z.writestr("export-manifest.json",body)
            z.writestr("SHA256SUMS.txt",sums if canonical else sums+"wrong\n")
        self.pin=digest(self.archive.read_bytes())
        self.doc["archiveSha256"]=self.pin

    def audit(self):
        data=encode(self.doc);self.path.write_bytes(data)
        return release_provenance(self.archive,self.pin,evidence=self.path,
                                  evidence_pin=digest(data),evidence_root=self.root)

    def test_exact_complete_synthetic_only_for_review(self):
        before=self.archive.read_bytes()
        result=self.audit()
        self.assertEqual(self.audit(),result)
        self.assertEqual(self.archive.read_bytes(),before)
        self.assertEqual(result["status"],"EVIDENCE_COMPLETE_FOR_REVIEW")
        self.assertEqual(result["exitCode"],0)
        self.assertTrue(result["technicalIntegrityVerified"])
        self.assertTrue(all(x["sourceEvidenceMatched"] for x in result["components"].values()))
        self.assertEqual(result["measuredRuntime"]["engine.exe"]["imports"]["delay"],["mimalloc.dll"])
        for flag in ("packagingAuthorized","externalRedistributionAuthorized","releaseAuthorized","releaseEligibilityEvaluated",
                     "sourceCorrespondenceIndependentlyEvaluated"):
            self.assertFalse(result[flag])

    def test_technical_pass_with_missing_notices_still_blocked(self):
        self.payload={k:v for k,v in self.payload.items() if not (k=="LICENSE.txt" or k.startswith("notices/"))}
        self.seal_archive()
        self.assertTrue(verify_export(self.archive,self.pin)["ok"])
        result=release_provenance(self.archive,self.pin)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertEqual(result["exitCode"],1)
        self.assertTrue({"root-license-missing","bundled-notices-missing","redirect-source-unverified",
                         "link-evidence-missing"} <= {x["code"] for x in result["blockers"]})

    def test_notice_omission_and_changed_bytes_are_distinct(self):
        self.payload.pop("notices/sdl.txt")
        self.payload["notices/zlib.txt"]=b"different exact notice"
        self.seal_archive()
        issues={(x["code"],x["component"]) for x in self.audit()["blockers"]}
        self.assertEqual(issues,{("notice-member-missing","sdl"),("notice-hash-mismatch","zlib")})

    def test_extra_notice_must_be_accounted_for(self):
        self.payload["notices/extras.txt"]=b"Unreviewed fixture text"
        self.seal_archive()
        problem,=self.audit()["blockers"]
        self.assertEqual(problem["code"],"notice-member-unreviewed")
        self.assertIn("notices/extras.txt",problem["detail"])

    def test_components_and_source_omissions_are_actionable(self):
        self.doc["components"].pop("fmt")
        self.doc["components"]["mimalloc-redirect"]["sourceEvidence"]=None
        self.assertEqual({(i["code"],i["component"]) for i in self.audit()["blockers"]},
                         {("component-evidence-missing","fmt"),("redirect-source-unverified","mimalloc-redirect"),
                          ("notice-member-unreviewed",None)})

    def test_prebuilt_redirect_bytes_are_not_source_evidence(self):
        raw=self.runtime["mimalloc-redirect.dll"]
        (self.root/"prebuilt.txt").write_bytes(raw)
        self.doc["components"]["mimalloc-redirect"]["sourceEvidence"]={
            "file":"prebuilt.txt","sha256":digest(raw),"revision":"prebuilt"}
        problem,=self.audit()["blockers"]
        self.assertEqual(problem["component"],"mimalloc-redirect")
        self.assertIn("A prebuilt PE is not source evidence",problem["detail"])

    def test_wrong_local_source_pin_and_traversal(self):
        source=self.doc["components"]["sdl"]["sourceEvidence"]
        source["sha256"]="0"*64
        problem,=self.audit()["blockers"]
        self.assertEqual(problem["code"],"source-evidence-invalid")
        self.assertIn("SHA-256 mismatch",problem["detail"])
        source["file"]="../outside.txt"
        problem,=self.audit()["blockers"]
        self.assertEqual(problem["code"],"source-evidence-invalid")
        self.assertIn("Invalid local file name",problem["detail"])

    def test_wrong_archive_or_runtime_row_is_refused(self):
        self.doc["archiveSha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"different archive"):
            self.audit()
        self.doc["archiveSha256"]=self.pin
        self.doc["runtime"]["mimalloc.dll"]="0"*64
        with self.assertRaisesRegex(ValueError,"different bytes: mimalloc.dll"):
            self.audit()

    def test_receipt_from_other_engine_or_omitted_static_library_is_blocked(self):
        self.link_receipt["engineSha256"]="0"*64
        self.doc["linkEvidence"]=self.bind_link()
        problem,=self.audit()["blockers"]
        self.assertEqual(problem["code"],"link-evidence-invalid")
        self.assertIn("exact archive engine",problem["detail"])
        self.link_receipt["engineSha256"]=self.rp["engine.exe"]
        self.link_receipt["inputs"].pop("sdl")
        self.doc["linkEvidence"]=self.bind_link()
        problem,=self.audit()["blockers"]
        self.assertIn("component roles",problem["detail"])

    def test_independent_pins_and_bad_technical_manifest_fail_closed(self):
        with self.assertRaisesRegex(ValueError,"archive does not match"):
            release_provenance(self.archive,"0"*64)
        self.path.write_bytes(encode(self.doc))
        with self.assertRaisesRegex(ValueError,"contract does not match"):
            release_provenance(self.archive,self.pin,evidence=self.path,evidence_root=self.root,evidence_pin="0"*64)
        self.seal_archive(canonical=False)
        with self.assertRaisesRegex(ValueError,"SHA256SUMS.txt differs"):
            self.audit()

    def test_fmod_zip_not_in_provenance_scope(self):
        self.payload["Release/fmod.dll"]=b"inert fmod fixture"
        self.payload["Start WindsBay Project.ps1"]=b"# inert unguarded"
        self.payload.pop(_CORE_NAME)
        self.payload["Release/engine.exe"]=b"another test runtime"
        self.seal_archive()
        self.assertTrue(verify_export(self.archive,self.pin)["ok"])
        with self.assertRaisesRegex(ValueError,"guarded PCM archive only"):
            release_provenance(self.archive,self.pin)

