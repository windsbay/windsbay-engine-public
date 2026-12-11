"""Bounded project-local include graph for guarded Windows exports.

This is not the script VM or a preprocessor. Only ordinary quoted portable
local .c includes on reachable entry paths are checked. External libraries,
nonportable paths and other directive shapes are outside the check.
"""
from collections import deque
import re

_ROOT = "project/program/"
_MAX_SCRIPT = 2 * 1024 * 1024
_MAX_TOTAL = 16 * 1024 * 1024
_MAX_REACHABLE = 512
_SCAN = re.compile(rb'/\*.*?(?:\*/|\Z)|//[^\r\n]*|"(?:\\[^\r\n]|[^"\\\r\n])*"|#[Ii][Nn][Cc][Ll][Uu][Dd][Ee](?=[ \t\r\n"])',
                   re.DOTALL)
_LITERAL = re.compile(rb'[ \t\r\n]*"([^"\r\n]+)"')
_PORTABLE = re.compile(rb'(?:[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}/){0,12}[A-Za-z0-9_-][A-Za-z0-9_.-]{0,61}\.[cC]')


def _local_includes(data):
    for token in _SCAN.finditer(data):
        if not token.group().startswith(b"#"):
            continue
        literal = _LITERAL.match(data, token.end())
        if literal is None:
            continue
        name = literal[1]
        # The native compiler routes this explicit namespace outside ProgramDirectory.
        # Do not reinterpret it as a local dependency or access its host location.
        if name.startswith(b"storm-engine\\"):
            continue
        relative = name.replace(b"\\",b"/")
        if _PORTABLE.fullmatch(relative) and all(not part.endswith(b".") for part in relative.split(b"/")):
            yield relative.decode("ascii")


def read_local_includes(manifest, entries, read):
    """Return the exact verified bytes of all reachable portable scripts."""
    inventory = {name.casefold():name for name in entries if name.startswith(_ROOT) and not name.endswith("/")}
    pending = deque((manifest[field], ()) for field in ("entry","diagnosticEntry"))
    seen = set()
    queued = {(_ROOT+name).casefold() for name,_ in pending}
    data = {}
    available = _MAX_TOTAL
    while pending:
        relative, parents = pending.popleft()
        key = (_ROOT+relative).casefold()
        if key in seen:
            continue
        if len(seen) >= _MAX_REACHABLE:
            raise ValueError("Guarded project exceeds the reachable script include budget")
        seen.add(key)
        if key not in inventory:
            raise ValueError("Missing project-local script include: " + " -> ".join((*parents,relative)))
        name = inventory[key]
        limit = min(_MAX_SCRIPT,available)
        source = read(name,limit)
        if len(source) > limit:
            raise ValueError(f"Script exceeds guarded include read budget: {name}")
        available -= len(source)
        data[name] = source
        chain = (*parents,name.removeprefix(_ROOT))
        for child in _local_includes(source):
            child_key = (_ROOT+child).casefold()
            if child_key not in queued:
                if len(queued) >= _MAX_REACHABLE:
                    raise ValueError("Guarded project exceeds the reachable script include budget")
                queued.add(child_key)
                pending.append((child,chain))
    return data
