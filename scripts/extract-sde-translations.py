#!/usr/bin/env python3
"""
Extract zh (Tranquility / 国际服) translations from CCP SDE JSONL or legacy YAML
into a single JSON for the plugin's translation import.

Inputs: a CCP JSONL ZIP, its extracted directory, or legacy
`fsd/{types,groups,categories,marketGroups}.yaml` from a CCP SDE
extraction (e.g., the contents of `sde.zip` unzipped under <sde_dir>).
The CCP SDE files are line-structured per top-level numeric ID with
8-language `name:` blocks; we don't need a real YAML parser — a small
stateful line scanner is enough and avoids loading 146MB into memory.

Output JSON shape:
  {
    "invTypes":        {"587": "锐影", ...},
    "invGroups":       {...},
    "invCategories":   {...},
    "invMarketGroups": {...}
  }

Usage:
    python3 extract-sde-translations.py <ccp_jsonl_zip_or_sde_dir> <path/to/zh-CN.json>
"""
from __future__ import annotations

import json
import re
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import BinaryIO
from zipfile import ZipFile

ID_RE = re.compile(r"^(\d+):\s*$")
ZH_RE = re.compile(r"^    zh:\s+(.*)$")
INDENT_FIELD = "    "  # 4 spaces = inside the name/nameID block


def _unquote(raw: str) -> str:
    """Strip YAML single/double quotes if present; unescape minimal forms."""
    s = raw.rstrip()
    if not s:
        return s
    if s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s[0] == '"' and s[-1] == '"':
        return s[1:-1].encode("utf-8").decode("unicode_escape")
    return s


def extract_zh(yaml_path: Path, name_field: str) -> dict[str, str]:
    """Stream a CCP SDE YAML, emit `{id: zh_name}` from each entry's localized name block.

    Most SDE files store the localized name under `name:` (types, groups, categories).
    `marketGroups.yaml` uses `nameID:` instead — and additionally carries a
    `descriptionID:` block (also localized) that we MUST NOT pick up, so the caller
    explicitly names which field to track.
    """
    name_re = re.compile(rf"^  {re.escape(name_field)}:\s*$")
    out: dict[str, str] = {}
    current_id: str | None = None
    in_name_block = False

    with yaml_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            m = ID_RE.match(line)
            if m:
                current_id = m.group(1)
                in_name_block = False
                continue
            if current_id is None:
                continue
            if name_re.match(line):
                in_name_block = True
                continue
            if in_name_block:
                m = ZH_RE.match(line)
                if m:
                    out[current_id] = _unquote(m.group(1))
                    in_name_block = False
                elif not line.startswith(INDENT_FIELD):
                    # Left the name block without finding zh — entry has no zh translation
                    in_name_block = False
    return out


def extract_jsonl(fh: BinaryIO) -> dict[str, str]:
    """Stream name.zh, never descriptions, English placeholders or synthetic names."""
    names: dict[str, str] = {}
    seen: set[int] = set()
    for line_number, line in enumerate(fh, 1):
        row = json.loads(line)
        key = row["_key"]
        if type(key) is not int or not 0 <= key <= 4294967295 or key in seen:
            raise ValueError(f"invalid or duplicate ID on line {line_number}: {key!r}")
        seen.add(key)
        name = (row.get("name") or {}).get("zh")
        if name is None or name == "":
            continue
        if not isinstance(name, str) or not name.strip() or len(name) > 255:
            raise ValueError(f"invalid zh name on line {line_number}, ID {key}")
        names[str(key)] = name
    return names


def main() -> int:
    if len(sys.argv) != 3:
        sys.stderr.write(__doc__ or "")
        return 2

    sde_dir = Path(sys.argv[1])
    out_path = Path(sys.argv[2])

    sources = {
        "invTypes": "types",
        "invGroups": "groups",
        "invCategories": "categories",
        "invMarketGroups": "marketGroups",
    }
    bundle: dict[str, dict[str, str]] = {}
    # The current JSONL bundle uses name.zh for all sources, including market groups.
    # Read directly from the archive without unpacking unrelated data into memory.
    with (ZipFile(sde_dir) if sde_dir.is_file() else nullcontext()) as archive:
        use_jsonl = archive is not None or (sde_dir / "types.jsonl").is_file()
        if use_jsonl:
            def open_entry(filename: str) -> BinaryIO:
                if archive is not None:
                    return archive.open(filename)
                return (sde_dir / filename).open("rb")

            with open_entry("_sde.jsonl") as fh:
                metadata = json.loads(fh.readline())
                sys.stderr.write(f"CCP build {metadata['buildNumber']} / {metadata['releaseDate']}\n")

        for key, basename in sources.items():
            if use_jsonl:
                with open_entry(basename + ".jsonl") as fh:
                    data = extract_jsonl(fh)
            else:
                field = "nameID" if basename == "marketGroups" else "name"
                data = extract_zh(sde_dir / "fsd" / (basename + ".yaml"), field)
            if not data:
                raise ValueError(f"missing zh names in {basename}")
            sys.stderr.write(f"{key:18s} {len(data):>6d} entries\n")
            bundle[key] = data

    # Compact JSON (no indent) keeps repo size down while staying diff-friendly.
    # Keys are stringified IDs to match JSON object semantics; consumers cast.
    out_path.write_text(
        json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    sys.stderr.write(f"wrote {out_path} ({out_path.stat().st_size:,} bytes)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
