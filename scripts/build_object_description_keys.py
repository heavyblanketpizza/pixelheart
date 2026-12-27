"""Generate the ID to localization-key index for Stardew Valley 1.6.15.
Run from repository root with PYTHONPATH=. and provide the game's Content directory.
The output contains only object IDs and localization keys. Never export localized text.
"""
import json
from pathlib import Path
import re
import sys

from meetcute_core.xnb_preview import _xnb_object, Reader, string_dictionary, MAX_PACKED


def payload(path):
    with path.open("rb") as stream:
        return stream.read(MAX_PACKED + 1)


def index(root):
    strings = string_dictionary(payload(root / 'Strings/Objects.xnb'))
    types, primary, data = _xnb_object(payload(root / 'Data/Objects.xnb'))
    if "StardewValley.GameData.Objects.ObjectData," not in types[primary - 1]:
        raise ValueError("Expected a Data/Objects dictionary.")
    if not types[1].startswith("Microsoft.Xna.Framework.Content.StringReader") or (
        "ReflectiveReader`1[[StardewValley.GameData.Objects.ObjectData," not in types[2]
    ):
        raise ValueError("Unexpected 1.6.15 reader table.")
    count = Reader(data).count(10000)
    # This one-off metadata extractor recognizes the stable 1.6.15 record prefix.
    # It never instantiates game readers and requires one verified prefix per row.
    result = {}
    for match in re.finditer(rb'\x02[\x01-\x64]([A-Za-z0-9_.\-]+)\x03\x02', data):
        reader = Reader(data)
        reader.pos = match.start()

        def text():
            if reader.seven() != 2:
                raise ValueError("Expected a string field.")
            return reader.string()

        item_id = text()
        if reader.seven() != 3 or match[1].decode() != item_id or item_id in result:
            raise ValueError(f"Unexpected object header or duplicate {item_id}.")
        text()  # Internal name.
        text()  # Display name.
        desc = text()
        token = re.fullmatch(r'\[LocalizedText Strings[\\/]Objects:([A-Za-z0-9_][A-Za-z0-9_.-]{0,239})\]', desc)
        if not token or not strings.get(token[1], '').strip():
            raise ValueError(f"Missing description for {item_id}.")
        result[item_id] = token[1]
    if len(result) != count or count != 807:
        raise ValueError(f"Expected all 807 rows, found {len(result)}/{count}.")
    return result


if __name__ == "__main__":
    print(json.dumps(index(Path(sys.argv[1])), indent=2, sort_keys=True))
