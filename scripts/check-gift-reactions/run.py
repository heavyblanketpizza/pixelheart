#!/usr/bin/env python3
"""Exercise an exported character using your own Stardew Valley 1.6.15 game code.

From the repository root, with a .NET 8 SDK on PATH, run

    uv run --locked python scripts/check-gift-reactions/run.py "/path/to/Stardew Valley"

Point it at a trusted, unmodified game folder. The .NET host must match the
game's architecture. On Apple Silicon with the Intel Mac game, add
--host /path/to/x64/dotnet if your SDK is ARM64.

The check runs headlessly using temporary files. It doesn't start SMAPI or
load a save. It simulates applying the generated Content Patcher conditions
and uses the real game methods for item lookup, taste and dialogue display.
"""

import argparse
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from meetcute_core.exporting import build_mod_archive
from meetcute_core.game_install import GameInstallError, inspect_game
from meetcute_core.gift_defaults import vanilla_gift_tastes
from meetcute_core.projects import new_project


def fixture(directory):
    document = new_project()
    character = document["character"]
    character.update(name="Finn", internal_name="Finn", romanceable=False, season="spring", day=8)
    reactions = {
        "love": ["Such a surprise, @!$h", "Best day ever!$h\nI mean it, @.$l", "This is my favorite!$h"],
        "like": ["Oh, thanks!", "How kind!$h"],
        "dislike": ["I have one already.$s", "It's the thought that counts."],
        "hate": ["I can't accept this.$a", "Maybe take it back?$s"],
        "neutral": ["Thank you, @.", "One of these again?", "Oh!$h#$b#That was kind."],
    }
    items = {"love": "395", "like": "22", "dislike": "330", "hate": "168", "neutral": "309"}
    character["gifts"] = {taste: ["(O)" + item] for taste, item in items.items()}
    character["gifts"]["reactions"] = reactions
    dialogue = {
        "AcceptGift_(O)309": ["An acorn?", "Thanks, @!$h#$b#I'll plant this tomorrow.", "Another little oak!$h"],
        "AcceptGift_(O)StardropTea": ["My favorite tea!$h", "A cup for two?"],
        "AcceptBirthdayGift_Positive": ["You remembered!$h", "Happy birthday to me!$h\nThanks, @!", "The best birthday yet!$l"],
        "AcceptBirthdayGift_Negative": ["On my birthday?$s", "Next time, maybe some cake?"],
    }
    for index, (key, lines) in enumerate(dialogue.items()):
        character["dialogues"].append({
            "id": f"gift{index}", "trigger": key, "text": lines[0], "alternatives": lines[1:],
        })

    portrait, sprite = directory / "portrait.png", directory / "sprite.png"
    Image.new("RGBA", (128, 192), "teal").save(portrait)
    Image.new("RGBA", (64, 320), "teal").save(sprite)
    original = deepcopy(character)
    payload = build_mod_archive(character, portrait, sprite, project_document=document)
    with ZipFile(BytesIO(payload)) as pack:
        def read(path):
            full_path, = (p for p in pack.namelist() if p.endswith("/" + path))
            return json.loads(pack.read(full_path))

        changes = read("content.json")["Changes"]
        backup = read("project.json")["character"]
        for field in ("gifts", "dialogues"):
            if backup[field] != original[field]:
                raise ValueError(f"Export changed the project backup's {field}.")
        tastes, = (c["Entries"] for c in changes if c["Target"] == "Data/NPCGiftTastes")
        npc, = tastes
        target = f"Characters/Dialogue/{npc}"
        patches = [c for c in changes if c["Target"] == target and c["Action"] == "EditData"]
        dialogue_file, = (c["FromFile"] for c in changes if c["Target"] == target and c["Action"] == "Load")
        return {
            "Name": npc, "Defaults": vanilla_gift_tastes(), "Assignments": items,
            "Expected": {**reactions, **dialogue}, "Dialogue": read(dialogue_file), "Patches": patches,
            "Tastes": tastes[npc],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=Path, help="Stardew Valley installation directory")
    parser.add_argument("--host", type=Path, help="Optional alternate dotnet executable to run the check")
    args = parser.parse_args()
    try:
        install = inspect_game(args.game)
    except GameInstallError as exc:
        parser.error(str(exc))
    if not (install.executable_dir / "Stardew Valley.dll").is_file():
        parser.error("Choose the installation folder containing the game binaries.")
    dotnet = shutil.which("dotnet")
    if not dotnet:
        parser.error("A .NET 8 SDK is required on PATH.")
    host = args.host.expanduser().resolve() if args.host else dotnet
    if args.host and not host.is_file():
        parser.error("Choose an existing dotnet executable for --host.")
    with tempfile.TemporaryDirectory(prefix="meetcute-reactions-") as tmp:
        directory = Path(tmp)
        for filename in ("GiftCheck.csproj", "Program.cs"):
            shutil.copyfile(HERE / filename, directory / filename)
        (directory / "fixture.json").write_text(json.dumps(fixture(directory)), encoding="utf-8")
        env = dict(os.environ, GameDirectory=str(install.executable_dir), DOTNET_CLI_HOME=tmp,
                   DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
        subprocess.run([dotnet, "build", "--disable-build-servers", "--verbosity", "quiet"], cwd=tmp, env=env, check=True)
        subprocess.run([host, "bin/Debug/net8.0/GiftCheck.dll", install.content], cwd=tmp, env=env, check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
