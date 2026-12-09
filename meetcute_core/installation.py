"""Read-only, bounded dependency discovery in a user-selected Mods folder."""
import json
import os
from pathlib import Path
import re


_SEMVER = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?\Z")


def loads_smapi_json(text):
    """Parse SMAPI's JSON5-style manifests (// and /* */ comments, trailing commas)."""
    if not isinstance(text, str):
        raise ValueError("Expected JSON text.")
    text = text.lstrip("\ufeff")
    out = []
    i, n = 0, len(text)
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
        elif ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("Unterminated block comment in JSON.")
            i = end + 2
        else:
            out.append(ch)
            i += 1
    no_comments = "".join(out)
    cleaned = []
    i, n = 0, len(no_comments)
    in_string = False
    escaped = False
    while i < n:
        ch = no_comments[i]
        if in_string:
            cleaned.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
        elif ch == '"':
            in_string = True
            cleaned.append(ch)
            i += 1
        elif ch == ",":
            j = i + 1
            while j < n and no_comments[j] in " \t\r\n":
                j += 1
            if j < n and no_comments[j] in "}]":
                i += 1
                continue
            cleaned.append(ch)
            i += 1
        else:
            cleaned.append(ch)
            i += 1
    return json.loads("".join(cleaned))


def format_smapi_version(value):
    """Format a SMAPI Version string or object ({MajorVersion, MinorVersion, PatchVersion})."""
    if isinstance(value, str):
        return value.strip() or "unknown"
    if isinstance(value, dict):
        lower = {k.casefold(): v for k, v in value.items() if isinstance(k, str)}
        major = lower.get("majorversion")
        minor = lower.get("minorversion")
        patch = lower.get("patchversion", 0)
        if (type(major) is int and type(minor) is int and type(patch) is int
                and major >= 0 and minor >= 0 and patch >= 0):
            base = f"{major}.{minor}.{patch}"
            prerelease = lower.get("prereleasetag") or lower.get("prerelease")
            if isinstance(prerelease, str) and prerelease.strip():
                base += "-" + prerelease.strip()
            return base
    return str(value) if value is not None else "unknown"


def _parse_semver(text):
    if not isinstance(text, str):
        return None
    match = _SEMVER.fullmatch(text.strip())
    if not match:
        return None
    major, minor, patch, pre, _build = match.groups()
    core = (int(major), int(minor), int(patch or 0))
    if not pre:
        return core, ()
    parts = tuple(pre.split("."))
    if any(not part for part in parts):
        return None
    return core, parts


def _compare_semver(a, b):
    core_a, pre_a = a
    core_b, pre_b = b
    if core_a != core_b:
        return -1 if core_a < core_b else 1
    if not pre_a and not pre_b:
        return 0
    if not pre_a:
        return 1
    if not pre_b:
        return -1
    for part_a, part_b in zip(pre_a, pre_b):
        if part_a == part_b:
            continue
        num_a, num_b = part_a.isdecimal(), part_b.isdecimal()
        if num_a and num_b:
            if int(part_a) != int(part_b):
                return -1 if int(part_a) < int(part_b) else 1
        elif num_a != num_b:
            return -1 if num_a else 1
        else:
            cf_a, cf_b = part_a.casefold(), part_b.casefold()
            if cf_a != cf_b:
                return -1 if cf_a < cf_b else 1
    if len(pre_a) != len(pre_b):
        return -1 if len(pre_a) < len(pre_b) else 1
    return 0


def dependency_report(mods_directory, manifest):
    required = [manifest.get("ContentPackFor", {}), *manifest.get("Dependencies", [])]
    required = [row for row in required if isinstance(row, dict) and row.get("UniqueID") and row.get("IsRequired", True)]
    found = {}
    scanned = 0
    for directory, subdirs, files in os.walk(mods_directory, followlinks=False):
        subdirs[:] = [name for name in subdirs if not name.startswith(".") and not (Path(directory) / name).is_symlink()]
        scanned += 1
        if scanned > 2048:
            break
        manifest_name = next((name for name in files if name.lower() == "manifest.json"), None)
        if manifest_name is None:
            continue
        subdirs[:] = []
        path = Path(directory) / manifest_name
        try:
            if path.is_symlink() or path.stat().st_size > 1024 * 1024:
                continue
            entry = loads_smapi_json(path.read_text(encoding="utf-8-sig"))
            if not isinstance(entry, dict):
                continue
            identity = entry.get("UniqueID")
            if isinstance(identity, str):
                found.setdefault(identity.casefold(), []).append(format_smapi_version(entry.get("Version")))
        except (OSError, ValueError, AttributeError):
            continue
    result = []
    for entry in required:
        identity = entry["UniqueID"]
        versions = found.get(identity.casefold(), [])
        minimum = entry.get("MinimumVersion", "")
        minimum_text = format_smapi_version(minimum) if minimum else ""
        status = "missing" if not versions else "review" if len(versions) > 1 else "found"
        version = versions[0] if len(versions) == 1 else ", ".join(versions)
        if status == "found" and minimum_text:
            parsed_version = _parse_semver(version)
            parsed_minimum = _parse_semver(minimum_text)
            if parsed_version is None or parsed_minimum is None:
                status = "review"
            elif _compare_semver(parsed_version, parsed_minimum) < 0:
                status = "old"
        result.append({"id": identity, "minimum_version": minimum, "version": version, "status": status})
    return result
