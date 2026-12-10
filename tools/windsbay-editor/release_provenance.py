"""Read-only evidence completeness for an exact, technically verified PCM ZIP."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import zipfile

from pcm_export_policy import PCM_RELEASE
from project_export import _check_name, _plain_path, _unique_json_fields
from pcm_inventory import _UCRT, _VC, _WINDOWS
from runtime_imports import read_imports
from verify_export import _identity, _verify_payload

# This deliberately covers the measured Windows PCM engine profile only.
# OS-provided imports are reported separately, not treated as bundled inputs.
_ROLES = {
    "windsbay-storm": "engine-source",
    "sdl": "static-link", "zlib": "static-link", "spdlog": "static-link",
    "fmt": "static-link", "sentry-native": "static-link",
    "fast-float": "compiled-header",
    "mimalloc": "import-library-and-dll", "mimalloc-redirect": "transitive-dll",
}
_LINKED = {name: role for name, role in _ROLES.items()
           if role in {"static-link", "compiled-header", "import-library-and-dll"}}
_SHA = re.compile(r"[a-f0-9]{64}")
_LOCAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}\.[A-Za-z0-9][A-Za-z0-9._-]{0,30}")
_NOTICE = re.compile(r"notices/[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.txt")
_MAX_ARCHIVE = 512*1024*1024
_MAX_DOCUMENT = 1024*1024
_MAX_EVIDENCE_FILE = 256*1024*1024


def _pin(value, label):
    if not isinstance(value, str) or not _SHA.fullmatch(value.lower()):
        raise ValueError(f"{label} must be an independent 64-digit SHA-256.")
    return value.lower()


def _fields(doc, names, label):
    if not isinstance(doc, dict) or set(doc) != set(names):
        raise ValueError(f"Invalid {label} fields.")
    return doc


def _stream_sha(stream, limit):
    digest = sha256()
    remaining = limit
    while chunk := stream.read(min(1024*1024, remaining+1)):
        remaining -= len(chunk)
        if remaining < 0:
            raise ValueError("Artifact exceeds the verification byte limit.")
        digest.update(chunk)
    return digest.hexdigest()


def _bounded(path, limit, *, keep=False, source=False):
    initial = _plain_path(path)
    if not 0 < initial.st_size <= limit:
        raise ValueError(f"Empty or oversized evidence: {path.name}")
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(initial):
            raise ValueError(f"Evidence changed while opening: {path.name}")
        if source and stream.read(2) == b"MZ":
            raise ValueError(f"A prebuilt PE is not source evidence: {path.name}")
        stream.seek(0)
        if keep:
            data = stream.read(limit+1)
            if len(data)>limit:
                raise ValueError(f"Evidence exceeds the byte limit: {path.name}")
            digest = sha256(data).hexdigest()
        else:
            data = None
            digest = _stream_sha(stream, limit)
        if (_identity(os.fstat(stream.fileno())) != _identity(initial)
                or _identity(_plain_path(path)) != _identity(initial)):
            raise ValueError(f"Evidence changed during verification: {path.name}")
    return digest, data


def _json(raw, label):
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_json_fields)
    except (ValueError, UnicodeError) as error:
        raise ValueError(f"Invalid {label} JSON: {error}") from error


def _local_ref(root, ref, *, label, document=False, revision=False):
    keys = {"file", "sha256", *({"revision"} if revision else ())}
    _fields(ref, keys, label)
    name = ref["file"]
    if not isinstance(name, str) or not _LOCAL.fullmatch(name) or name.endswith("."):
        raise ValueError(f"Invalid local file name for {label}.")
    _check_name(name)
    pin = _pin(ref["sha256"], label)
    if revision and (not isinstance(ref["revision"], str) or not ref["revision"].strip()
                     or len(ref["revision"]) > 256 or not ref["revision"].isascii()
                     or any(ord(char) < 32 or ord(char) == 127 for char in ref["revision"])):
        raise ValueError(f"Missing or invalid exact revision for {label}.")
    digest, data = _bounded(root / name, _MAX_DOCUMENT if document else _MAX_EVIDENCE_FILE, keep=document, source=revision)
    if digest != pin:
        raise ValueError(f"SHA-256 mismatch for {label}: {name}.")
    return data


def _runtime(archive, infos, records):
    result = {}
    external = set()
    edges = set()
    for name in sorted(PCM_RELEASE):
        key = f"Release/{name}"
        item = infos[key]
        imports = read_imports(archive.read(item))
        for table in imports.values():
            for dep in table:
                if dep in PCM_RELEASE:
                    edges.add((name, dep))
                elif dep in _WINDOWS | _VC | _UCRT:
                    external.add(dep)
                else:
                    raise ValueError(f"Unaccounted PCM archive dependency: {name} -> {dep}.")
        result[name] = {**records[key], "imports": imports}
    if edges != {("engine.exe", "mimalloc.dll"), ("mimalloc.dll", "mimalloc-redirect.dll")}:
        raise ValueError("Archive PE closure differs from the measured PCM dependency graph.")
    return result, sorted(external)


def _review(doc, root, digest, runtime, records):
    blockers = []
    notice = {path: meta["sha256"] for path, meta in records.items()
              if path == "LICENSE.txt" or path.startswith("notices/")}
    def block(code, detail, component=None):
        blockers.append({"code": code, "component": component, "detail": detail})
    if not records.get("LICENSE.txt", {}).get("size"):
        block("root-license-missing", "Bundle must contain the reviewed nonempty LICENSE.txt.", "windsbay-storm")
    else:
        _pin(notice["LICENSE.txt"], "license member")
    if not any(path.startswith("notices/") and records[path]["size"] for path in notice):
        block("bundled-notices-missing", "No nonempty bundled component notices were found.")
    if doc is None:
        block("evidence-contract-missing", "Provide a separately SHA-pinned provenance contract for this exact archive.")
        entries, linked = {}, None
    else:
        _fields(doc, {"provenanceSchemaVersion", "archiveSha256", "runtime", "linkEvidence", "components"},
                "provenance contract")
        if type(doc["provenanceSchemaVersion"]) is not int or doc["provenanceSchemaVersion"] != 1:
            raise ValueError("Unsupported provenance contract version.")
        if _pin(doc["archiveSha256"], "Contract archive") != digest:
            raise ValueError("Provenance contract is for a different archive.")
        _fields(doc["runtime"], runtime, "runtime provenance")
        for name, data in runtime.items():
            if _pin(doc["runtime"][name], name) != data["sha256"]:
                raise ValueError(f"Runtime provenance refers to different bytes: {name}.")
        linked, entries = doc["linkEvidence"], doc["components"]
        if not isinstance(entries, dict) or set(entries)-set(_ROLES):
            raise ValueError("Unknown or invalid component in the PCM provenance contract.")
    if linked is None:
        block("link-evidence-missing", "No exact-engine library/header receipt was supplied.")
    else:
        try:
            link_doc = _json(_local_ref(root, linked, label="link receipt", document=True), "link receipt")
            _fields(link_doc, {"engineSha256", "inputs"}, "link receipt")
            if _pin(link_doc["engineSha256"], "Linked engine") != runtime["engine.exe"]["sha256"]:
                raise ValueError("Link receipt does not identify this exact archive engine.")
            if link_doc["inputs"] != _LINKED:
                raise ValueError("Link receipt does not match the measured library/header component roles.")
        except (OSError, ValueError) as error:
            block("link-evidence-invalid", str(error))
    checked = {}
    reviewed_notice_names = set()
    for component, role in _ROLES.items():
        row = entries.get(component)
        checked[component] = {"role": role, "noticesMatched": [], "sourceEvidenceMatched": False}
        if row is None:
            block("component-evidence-missing", "Provide the exact notice mapping and source evidence.", component)
            if component == "mimalloc-redirect":
                block("redirect-source-unverified", "A prebuilt redirect DLL or its upstream blob is not source evidence.", component)
            continue
        _fields(row, {"notices", "sourceEvidence"}, component)
        mappings = row["notices"]
        if not isinstance(mappings, dict) or len(mappings)>8:
            raise ValueError(f"Invalid notice mapping for {component}.")
        if not mappings or (component == "windsbay-storm" and "LICENSE.txt" not in mappings):
            block("component-notice-missing", "No complete bundled notice reference was supplied.", component)
        for path, thumb in sorted(mappings.items()):
            if path != "LICENSE.txt" or component != "windsbay-storm":
                if not _NOTICE.fullmatch(path):
                    raise ValueError(f"Invalid bundled notice path for {component}: {path}")
            reviewed_notice_names.add(path)
            pin = _pin(thumb, f"Notice {path}")
            if not records.get(path, {}).get("size"):
                block("notice-member-missing", f"Missing or empty member: {path}.", component)
            elif notice.get(path) != pin:
                block("notice-hash-mismatch", f"Bundled notice bytes do not match review: {path}.", component)
            else:
                checked[component]["noticesMatched"].append(path)
        source = row["sourceEvidence"]
        if source is None:
            code = "redirect-source-unverified" if component == "mimalloc-redirect" else "source-evidence-missing"
            block(code, "No locally verifiable corresponding-source evidence was supplied.", component)
        else:
            try:
                _local_ref(root, source, label=f"{component} source evidence", revision=True)
                checked[component]["sourceEvidenceMatched"] = True
                checked[component]["declaredSourceRevision"] = source["revision"]
            except (OSError, ValueError) as error:
                block("source-evidence-invalid", str(error), component)
    if doc is not None:
        for path in sorted(set(notice) - reviewed_notice_names):
            block("notice-member-unreviewed", f"Bundled notice not covered by the pinned contract: {path}.")
    return checked, blockers


def release_provenance(path, archive_pin, *, evidence=None, evidence_pin=None, evidence_root=None):
    """Match exact local artifacts, never authorize release or provide a legal opinion."""
    wanted = _pin(archive_pin, "Archive SHA-256")
    doc = root = contract_pin = None
    if any(v is not None for v in (evidence, evidence_pin, evidence_root)):
        if any(v is None for v in (evidence, evidence_pin, evidence_root)):
            raise ValueError("Provide --evidence, --evidence-sha256 and --evidence-directory together.")
        contract_pin = _pin(evidence_pin, "Evidence SHA-256")
        root = Path(evidence_root).absolute()
        _plain_path(root, directory=True)
        saved, raw = _bounded(Path(evidence).absolute(), _MAX_DOCUMENT, keep=True)
        if saved != contract_pin:
            raise ValueError("Provenance contract does not match its independent SHA-256.")
        doc = _json(raw, "provenance contract")
        if doc is None:
            raise ValueError("Provenance contract must be a JSON object.")
    source = Path(path).absolute()
    initial = _plain_path(source)
    if not 0 < initial.st_size <= _MAX_ARCHIVE:
        raise ValueError("Empty or oversized release archive (512 MiB limit).")
    with source.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(initial):
            raise ValueError("Release archive changed while opening.")
        digest = _stream_sha(stream, _MAX_ARCHIVE)
        if digest != wanted:
            raise ValueError("Release archive does not match its independent SHA-256.")
        stream.seek(0)
        try:
            with zipfile.ZipFile(stream) as archive:
                if len(archive.infolist()) > 4096:
                    raise ValueError("Release archive exceeds 4096 entries.")
                verified, _, infos, _, records = _verify_payload(archive, for_restore=True)
                if "Release/fmod.dll" in infos:
                    raise ValueError("Release provenance supports the guarded PCM archive only.")
                runtime, platform = _runtime(archive, infos, records)
                components, blockers = _review(doc, root, digest, runtime, records)
        except (zipfile.BadZipFile, UnicodeError) as error:
            raise ValueError(f"Invalid release ZIP: {error}") from error
        if (_identity(os.fstat(stream.fileno())) != _identity(initial)
                or _identity(_plain_path(source)) != _identity(initial)):
            raise ValueError("Release archive changed during verification.")
    return {
        "provenanceReportVersion": 1,
        "status": "BLOCKED" if blockers else "EVIDENCE_COMPLETE_FOR_REVIEW",
        "archiveSha256": digest, "evidenceSha256": contract_pin,
        "technicalIntegrityVerified": True, "verifiedPayload": verified,
        "measuredRuntime": runtime, "externalPlatformImports": platform,
        "components": components, "blockers": blockers,
        "packagingAuthorized": False, "externalRedistributionAuthorized": False, "releaseAuthorized": False,
        "releaseEligibilityEvaluated": False, "sourceCorrespondenceIndependentlyEvaluated": False,
        "exitCode": int(bool(blockers)),
    }

