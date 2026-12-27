"""Handcrafted 16x16 Stardew-palette pixel icons for Heart Events Studio.

Every icon is drawn on an integer pixel grid with nearest-neighbor rendering
at 1x and 2x DPR, matching ``meetcute.story_icons`` and ``meetcute.craft_icons``
so the studio never falls back to OS color emojis or inconsistent Unicode glyphs.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

from ..skin import COLORS

_ICON_CACHE: dict[tuple, QIcon] = {}
_PIXMAP_CACHE: dict[tuple, QPixmap] = {}
_MAX_ICON_CACHE = 256
_MAX_PIXMAP_CACHE = 256

# Palette legend shared across all 16x16 matrices:
#   .  transparent
#   o  primary outline / dark ink (cedar_dark / text / wood_outer)
#   i  interior dark line / detail ink
#   f  warm parchment / paper fill
#   h  highlight / warm cream sheen
#   w  warm wood / cedar midtone
#   g  meadow sage green (primary)
#   G  bright sage highlight
#   y  warm Stardew gold
#   Y  soft gold highlight (wood_lip)
#   r  Stardew crimson / rose accent
#   R  soft rose highlight
#   b  sky / rain blue
#   B  light sky highlight

_ICON_MATRICES: dict[str, tuple[str, ...]] = {
    "play": (
        "................",
        "....oo..........",
        "....oGo.........",
        "....oGGo........",
        "....oGGgo.......",
        "....oGGggo......",
        "....oGGgggo.....",
        "....oGGggggo....",
        "....oGGggggo....",
        "....oGGgggo.....",
        "....oGGggo......",
        "....oGGgo.......",
        "....oGGo........",
        "....oGo.........",
        "....oo..........",
        "................",
    ),
    "pause": (
        "................",
        "................",
        "...oooo..oooo...",
        "...oGGo..oGGo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oGgo..oGgo...",
        "...oggo..oggo...",
        "...oooo..oooo...",
        "................",
        "................",
    ),
    "stop": (
        "................",
        "................",
        "...oooooooooo...",
        "...oRRRRRRRRo...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...oRrrrrrrro...",
        "...orrrrrrrro...",
        "...oooooooooo...",
        "................",
        "................",
    ),
    "prev": (
        "................",
        "................",
        "..ooo......oo...",
        "..oHo.....oHo...",
        "..oHo....oHwo...",
        "..oHo...oHwwo...",
        "..oHo..oHwwwo...",
        "..oHo.oHwwwwo...",
        "..oHo.oHwwwwo...",
        "..oHo..oHwwwo...",
        "..oHo...oHwwo...",
        "..oHo....oHwo...",
        "..oHo.....oHo...",
        "..ooo......oo...",
        "................",
        "................",
    ),
    "next": (
        "................",
        "................",
        "...oo......ooo..",
        "...oHo.....oHo..",
        "...owHo....oHo..",
        "...owwHo...oHo..",
        "...owwwHo..oHo..",
        "...owwwwHo.oHo..",
        "...owwwwHo.oHo..",
        "...owwwHo..oHo..",
        "...owwHo...oHo..",
        "...owHo....oHo..",
        "...oHo.....oHo..",
        "...oo......ooo..",
        "................",
        "................",
    ),
    "rewind": (
        "................",
        "................",
        "......oo....oo..",
        ".....oHo...oHo..",
        "....oHwo..oHwo..",
        "...oHwwo.oHwwo..",
        "..oHwwwooHwwwo..",
        ".oHwwwwooHwwwo..",
        ".oHwwwwooHwwwo..",
        "..oHwwwooHwwwo..",
        "...oHwwo.oHwwo..",
        "....oHwo..oHwo..",
        ".....oHo...oHo..",
        "......oo....oo..",
        "................",
        "................",
    ),
    "fast_forward": (
        "................",
        "................",
        "..oo....oo......",
        "..oHo...oHo.....",
        "..owHo..owHo....",
        "..owwHo.owwHo...",
        "..owwwHoowwwHo..",
        "..owwwHoowwwwHo.",
        "..owwwHoowwwwHo.",
        "..owwwHoowwwHo..",
        "..owwHo.owwHo...",
        "..owHo..owHo....",
        "..oHo...oHo.....",
        "..oo....oo......",
        "................",
        "................",
    ),
    "camera": (
        "................",
        "................",
        ".....oooooo.....",
        "....oYYYYYYo....",
        ".ooooowwwwooooo.",
        "oYYYYYYYYYYYYYYo",
        "oYwwwwwwwwwwrYYo",
        "oYwwwboooobwwwYo",
        "oYwwboBffBbowwYo",
        "oYwwboBbbBbowwYo",
        "oYwwbobbbobowwYo",
        "oYwwwboooobwwwYo",
        "oYwwwwwwwwwwwwYo",
        ".oooooooooooooo.",
        "................",
        "................",
    ),
    "dialogue": (
        "................",
        "..oooooooooooo..",
        ".offffffffffffo.",
        "offffffffffffffo",
        "offiiiiiiiiifffo",
        "offffffffffffffo",
        "offiiiiiiiiiiffo",
        "offffffffffffffo",
        "offiiiiiiifffffo",
        "offffffffffffffo",
        ".oofffffffffffo.",
        "..ooffoooooooo..",
        "..offo..........",
        "..ofo...........",
        "..oo............",
        "................",
    ),
    "walk": (
        "................",
        "....oooo........",
        "...oYyyyo.......",
        "...oYyyyo.......",
        "...oYyyyo.......",
        "...oYyyyo.......",
        "..oYyyyyyoo.....",
        "..ooooooooo.....",
        "................",
        "........oooo....",
        ".......oYyyyo...",
        ".......oYyyyo...",
        ".......oYyyyo...",
        "......oYyyyyyoo.",
        "......ooooooooo.",
        "................",
    ),
    "pose": (
        "................",
        "......oooo......",
        ".....oYffYo.....",
        ".....offffo.....",
        "......oooo......",
        "..oo..oGGo..oo..",
        ".oYYooGggGooYYo.",
        "..ooooggggoooo..",
        ".....oggggo.....",
        ".....oggggo.....",
        ".....oYooYo.....",
        "....oYyo.oyYo...",
        "...oYyo...oyYo..",
        "...ooo.....ooo..",
        "................",
        "................",
    ),
    "prop": (
        "................",
        "......oooo......",
        ".....oYYYYo.....",
        "...ooowwwwooo...",
        "..oYYYYYYYYYYo..",
        "..oYwoYYYYowYo..",
        "..oYwoYffYowYo..",
        "..oYwoYffYowYo..",
        "..oYwoYyyYowYo..",
        "..oYwoYYYYowYo..",
        "..oYwoooooowYo..",
        "..oYYYYYYYYYYo..",
        "...oooooooooo...",
        "....oowwwwoo....",
        "....oooooooo....",
        "................",
    ),
    "choice": (
        "................",
        "......oooo......",
        "..ooooYYYYooo...",
        ".oYYYYYYYYYYYo..",
        "oYYYYYYYYYYYYYo.",
        ".oYYYYYYYYYYYo..",
        "..oooooyyoooo...",
        "......oyyo......",
        "...oooyyyoooo...",
        "..oGGGGGGGGGGoo.",
        ".oGGGGGGGGGGGGGo",
        "..oGGGGGGGGGGoo.",
        "......oyyo......",
        "......oyyo......",
        ".....oooooo.....",
        "................",
    ),
    "scene": (
        "................",
        ".oooooooooooooo.",
        "oYYoYYoYYoYYoYYo",
        "oYooYooYooYooYoo",
        "oooooooooooooooo",
        "offffffffffffffo",
        "offfYYYYYYYYfffo",
        "offfYwwwwwwYfffo",
        "offfYwffffwYfffo",
        "offfYwffffwYfffo",
        "offfYwwwwwwYfffo",
        "offfYYYYYYYYfffo",
        "offffffffffffffo",
        ".oooooooooooooo.",
        "................",
        "................",
    ),
    "music": (
        "................",
        ".......oooooooo.",
        "......oYYYYYYYYo",
        "......oYyyyyyyYo",
        "......oYooooooo.",
        "......oYo....oYo",
        "......oYo....oYo",
        "......oYo....oYo",
        "......oYo....oYo",
        "...ooooYo.ooooYo",
        "..oYYYYYo.oYYYYo",
        "..oYyyyyo.oYyyyo",
        "..oYyyyyo.oYyyyo",
        "...ooooo...oooo.",
        "................",
        "................",
    ),
    "gift": (
        "................",
        "...ooo....ooo...",
        "..oRRRo..oRRRo..",
        "...oRrrrrrrRo...",
        ".oooooorroooooo.",
        "oYYYYYorroYYYYYo",
        "oYyyyyorroYyyyyo",
        ".oooooorroooooo.",
        "..oYYYorroYYYo..",
        "..oYyyorroYyyo..",
        "..oYyyorroYyyo..",
        "..oYyyorroYyyo..",
        "..oYyyorroYyyo..",
        "..oooooooooooo..",
        "................",
        "................",
    ),
    "clock": (
        "................",
        "....oooooooo....",
        "..ooYYYYYYYYoo..",
        ".oYYffffffffYYo.",
        ".oYffffiiffffYo.",
        "oYfffffiifffffYo",
        "oYfffffiifffffYo",
        "oYfffffiirrrffYo",
        "oYfffffiirrrffYo",
        "oYffffffffffffYo",
        "oYffffffffffffYo",
        ".oYffffffffffYo.",
        ".oYYffffffffYYo.",
        "..ooYYYYYYYYoo..",
        "....oooooooo....",
        "................",
    ),
    "calendar": (
        "................",
        "...oo......oo...",
        ".ooRRo....oRRoo.",
        "oRRRRRRRRRRRRRRo",
        "oRrrrrrrrrrrrrRo",
        "oooooooooooooooo",
        "offffffffffffffo",
        "offooffooffooffo",
        "offooffooffooffo",
        "offffffffffffffo",
        "offooffRRffooffo",
        "offooffRRffooffo",
        "offffffffffffffo",
        ".oooooooooooooo.",
        "................",
        "................",
    ),
    "sparkle": (
        "................",
        "............o...",
        "...........oYo..",
        "..........oYfo..",
        "......o....oYo..",
        ".....oYo....o...",
        ".....oYo........",
        "....oYyyo.......",
        ".oooYyffYooo....",
        "oYYYfffffYYYo...",
        ".oooYyffYooo....",
        "....oYyyo.......",
        ".....oYo........",
        ".....oYo........",
        "......o.........",
        "................",
    ),
    "wrench": (
        "................",
        ".........oooo...",
        "........oYYYYo..",
        ".......oYffoYo..",
        ".......oYfoo....",
        ".......oYfffYo..",
        "......oYyyyyYo..",
        ".....oYyyyyoo...",
        "....oYyyyyo.....",
        "...oYyyyyo......",
        "..oYyyyyo.......",
        ".oYffyyo........",
        ".oYffyo.........",
        "..oooo..........",
        "................",
        "................",
    ),
    "warning": (
        "................",
        ".......oo.......",
        "......oYYo......",
        ".....oYyyYo.....",
        ".....oYyyYo.....",
        "....oYyooyYo....",
        "....oYyooyYo....",
        "...oYyyooyyYo...",
        "...oYyyooyyYo...",
        "..oYyyyooyyyYo..",
        "..oYyyyyyyyyYo..",
        ".oYyyyyooyyyyYo.",
        ".oYyyyyooyyyyYo.",
        ".oYyyyyyyyyyyYo.",
        "..oooooooooooo..",
        "................",
    ),
    "check": (
        "................",
        "................",
        "............oo..",
        "...........oGGo.",
        "..........oGGgo.",
        ".........oGGgo..",
        "..oo....oGGgo...",
        ".oGGo..oGGgo....",
        ".oGGgooGGgo.....",
        "..oGGGGGgo......",
        "...oGGGGgo......",
        "....oGGgo.......",
        ".....ogo........",
        "......o.........",
        "................",
        "................",
    ),
    "error": (
        "................",
        "....oooooooo....",
        "..ooRRRRRRRRoo..",
        ".oRRrrrrrrrrRRo.",
        ".oRrffrrrrffrRo.",
        "oRrrfffrrfffrrRo",
        "oRrrrffffffrrrRo",
        "oRrrrrffffrrrrRo",
        "oRrrrrffffrrrrRo",
        "oRrrrffffffrrrRo",
        "oRrrfffrrfffrrRo",
        ".oRrffrrrrffrRo.",
        ".oRRrrrrrrrrRRo.",
        "..ooRRRRRRRRoo..",
        "....oooooooo....",
        "................",
    ),
    "info": (
        "................",
        "....oooooooo....",
        "..ooYYYYYYYYoo..",
        ".oYYffffffffYYo.",
        ".oYffffooffffYo.",
        "oYfffffoofffffYo",
        "oYffffffffffffYo",
        "oYffffooofffffYo",
        "oYfffffoofffffYo",
        "oYfffffoofffffYo",
        "oYfffffoofffffYo",
        ".oYfffoooofffYo.",
        ".oYYffffffffYYo.",
        "..ooYYYYYYYYoo..",
        "....oooooooo....",
        "................",
    ),
    "plus": (
        "................",
        "................",
        "......oooo......",
        "......oHHo......",
        "......oHwo......",
        "......oHwo......",
        "..oooooHwooooo..",
        "..oHHHHHHwwwwo..",
        "..oHwwwwwwwwwo..",
        "..oooooHwooooo..",
        "......oHwo......",
        "......oHwo......",
        "......owwo......",
        "......oooo......",
        "................",
        "................",
    ),
    "more": (
        "................",
        "................",
        "................",
        "................",
        "................",
        "................",
        "..ooo..ooo..ooo.",
        ".oHwo.oHwo.oHwo.",
        ".owwo.owwo.owwo.",
        "..ooo..ooo..ooo.",
        "................",
        "................",
        "................",
        "................",
        "................",
        "................",
    ),
    "eye": (
        "................",
        "................",
        "................",
        "....oooooooo....",
        "..ooffffffffoo..",
        ".offffboobffffo.",
        "offffboBbobffffo",
        "offffbobBobffffo",
        "offffboooobffffo",
        ".offfffffffffFo.",
        "..ooffffffffoo..",
        "....oooooooo....",
        "................",
        "................",
        "................",
        "................",
    ),
    "expand": (
        "................",
        ".ooooo....ooooo.",
        ".oHHHo....oHHHo.",
        ".oHoo......ooHo.",
        ".oHo.o....o.oHo.",
        ".oo...o..o...oo.",
        "................",
        "................",
        "................",
        "................",
        ".oo...o..o...oo.",
        ".oHo.o....o.oHo.",
        ".oHoo......ooHo.",
        ".oHHHo....oHHHo.",
        ".ooooo....ooooo.",
        "................",
    ),
    "kiss": (
        "................",
        ".........oo..oo.",
        "........oRRoRRo.",
        "........oRrrrro.",
        "..ooo.oo.orrrro.",
        ".oRRRoRRRo.rro..",
        "oRffrrrrrRo.o...",
        "oRfrrrrrrrRo....",
        "oRrrrrrrrrRo....",
        ".oRrrrrrrRo.....",
        "..oRrrrrRo......",
        "...oRrrRo.......",
        "....oRRo........",
        ".....oo.........",
        "................",
        "................",
    ),
    "book": (
        "................",
        "................",
        ".oooooo..oooooo.",
        "oYfffffoofffffYo",
        "oYfiiiifofiiifYo",
        "oYfffffoofffffYo",
        "oYfiiiifofiiifYo",
        "oYfffffoofffffYo",
        "oYfiiiifofiiifYo",
        "oYfffffoofffffYo",
        "oYfffffoofffffYo",
        "oYYYYYYooYYYYYYo",
        ".oooooooooooooo.",
        "................",
        "................",
        "................",
    ),
    "palette": (
        "................",
        "....oooooooo....",
        "..ooYYYYYYYYoo..",
        ".oYYwwrrwwggYYo.",
        "oYwwwwrrwwggwYYo",
        "oYwwbbwwwwwwwyyo",
        "oYwwbbwwwwwyyYYo",
        "oYwwwwwwwwwyyYo.",
        "oYwwwRwwwwwwYo..",
        "oYwwwRwwwoooo...",
        ".oYwwwwwwo......",
        "..ooYYYYYo......",
        "....ooooo.......",
        "................",
        "................",
        "................",
    ),
    "code": (
        "................",
        "................",
        "........oo......",
        ".......oYo......",
        "...oo..oYo..oo..",
        "..oHo.oYo...oHo.",
        ".oHwo.oYo....oHo",
        "oHwo..oYo....oHo",
        ".oHwo.oYo...oHo.",
        "..oHo.oYo..oHo..",
        "...oo.oYo..oo...",
        "......oYo.......",
        "......oo........",
        "................",
        "................",
        "................",
    ),
    "lock": (
        "................",
        ".....oooooo.....",
        "....oYYYYYYo....",
        "....oYo..oYo....",
        "....oYo..oYo....",
        "....oYo..oYo....",
        "..oooooooooooo..",
        "..oYYYYYYYYYYo..",
        "..oYyyyyyyyyYo..",
        "..oYyyyoooyyYo..",
        "..oYyyyoooyyYo..",
        "..oYyyyyoyyyYo..",
        "..oYyyyyyyyyYo..",
        "..oooooooooooo..",
        "................",
        "................",
    ),
    "star": (
        "................",
        ".......oo.......",
        "......oYYo......",
        "......oYyo......",
        ".....oYyyYo.....",
        ".ooooYyyyyYoooo.",
        "oYYYYYffffYYYYYo",
        ".oYYYffffffYYYo.",
        "..ooYyyyyyyYoo..",
        "...oYyyyyyyYo...",
        "..oYyyYooYyyYo..",
        "..oYyo....oyYo..",
        ".oYyo......oyYo.",
        ".ooo........ooo.",
        "................",
        "................",
    ),
    "search": (
        "................",
        "....oooooo......",
        "..ooBBBBBBoo....",
        ".oBBffffffBBo...",
        ".oBffBBffffBo...",
        "oBffBffffffBBo..",
        "oBfffffffffBBo..",
        "oBfffffffffBBo..",
        ".oBfffffffBBo...",
        ".oBBffffffBBo...",
        "..ooBBBBBBooYo..",
        "....oooooo.oYYo.",
        "............oYYo",
        ".............oo.",
        "................",
        "................",
    ),
    "rain": (
        "................",
        ".....ooooo......",
        "...oofffffoo....",
        "..offfffffBBo...",
        ".offffffffBBBo..",
        ".oBffffffffBBo..",
        "..ooBBBBBBBoo...",
        "....ooooooo.....",
        "................",
        "...oo..oo..oo...",
        "..oBo.oBo.oBo...",
        "..oo..oo..oo....",
        "....oo..oo..oo..",
        "...oBo.oBo.oBo..",
        "...oo..oo..oo...",
        "................",
    ),
    "sunset": (
        "................",
        ".oooooooooooooo.",
        "oBBBBBBBBBBBBBBo",
        "oBYYYYYYYYYYYYBo",
        "oYyyyyyRRyyyyyYo",
        "oYyyyRRRRRRyyyYo",
        "oYyyRRRRRRRRyyYo",
        "oRRRrrrrrrrrRRRo",
        "oRRrrrrrrrrrrRRo",
        "oRwwwwwwwwwwwwRo",
        "owwwoooowwwoooow",
        "owwwwoowwwwwwoow",
        "owwwwwwwwwwwwwwo",
        ".oooooooooooooo.",
        "................",
        "................",
    ),
    "cooking": (
        "................",
        ".....o..o..o....",
        "....oYo.oYo.....",
        ".....o...o......",
        "..oooooooooooo..",
        ".oRRRRRRRRRRRRo.",
        "ooRrrrrrrrrrrRoo",
        "oYooooooooooooYo",
        "..oYYYYYYYYYYo..",
        "..oYwwwwwwwwYo..",
        "..oYwwwwwwwwYo..",
        "..oYwwwwwwwwYo..",
        "...oooooooooo...",
        "................",
        "................",
        "................",
    ),
    "saloon": (
        "................",
        "....oooooooo....",
        "...offffffffo...",
        "..offfffffffoo..",
        "..oooooooooooo..",
        "..oYYYYYYYYYYooo",
        "..oYyyyyyyyyYoYo",
        "..oYyyyyyyyyYoYo",
        "..oYyyyyyyyyYoYo",
        "..oYyyyyyyyyYooo",
        "..oYyyyyyyyyYo..",
        "..oYyyyyyyyyYo..",
        "..oYYYYYYYYYYo..",
        "...oooooooooo...",
        "................",
        "................",
    ),
    "lighting": (
        "................",
        ".......oo.......",
        "..o....oo....o..",
        "...o..oooo..o...",
        "....ooYYYYoo....",
        "...oYffYYYYYo...",
        ".oooYfYYYYyyooo.",
        ".oooYYYYyyyyooo.",
        "...oYYYyyyyyo...",
        "....ooYYYYoo....",
        "...o..oooo..o...",
        "..o....oo....o..",
        ".......oo.......",
        "................",
        "................",
        "................",
    ),
    "folder": (
        "................",
        "................",
        ".ooooo..........",
        "oYYYYYo.........",
        "oYyyyyooooooo...",
        "oYYYYYYYYYYYYo..",
        "oYyyyyyyyyyyYo..",
        "oYyyyyyyyyyyYo..",
        "oYyyyyyyyyyyYo..",
        "oYyyyyyyyyyyYo..",
        "oYyyyyyyyyyyYo..",
        "oYyyyyyyyyyyYo..",
        "oYYYYYYYYYYYYo..",
        ".oooooooooooo...",
        "................",
        "................",
    ),
    "copy": (
        "................",
        "....ooooooooo...",
        "....oYYYYYYYYo..",
        "....oYffffffYo..",
        ".oooooooooffYo..",
        "oYYYYYYYYoYfYo..",
        "oYffffffYoYfYo..",
        "oYfiiiifYoYfYo..",
        "oYffffffYoYfYo..",
        "oYfiiiifYoYYYo..",
        "oYffffffYooooo..",
        "oYffffffYo......",
        "oYYYYYYYYo......",
        ".oooooooo.......",
        "................",
        "................",
    ),
    "trash": (
        "................",
        ".....oooooo.....",
        "..oooYYYYYYooo..",
        ".oYYYYYYYYYYYYo.",
        "..oooooooooooo..",
        "...oYffffffYo...",
        "...oYfioiofYo...",
        "...oYfioiofYo...",
        "...oYfioiofYo...",
        "...oYfioiofYo...",
        "...oYfioiofYo...",
        "...oYffffffYo...",
        "...oYYYYYYYYo...",
        "....oooooooo....",
        "................",
        "................",
    ),
}

_DOT_MATRIX: tuple[str, ...] = (
    "..oooo..",
    ".oHgggo.",
    "oHgggggo",
    "oggggggo",
    "oggggggo",
    "oggggggo",
    ".oggggo.",
    "..oooo..",
)

EVENT_ICON_NAMES: frozenset[str] = frozenset(_ICON_MATRICES.keys())


def _colors_fingerprint() -> tuple[tuple[str, str], ...]:
    return tuple(COLORS.items())


def _palette_for(mode: QIcon.Mode, tone: str) -> dict[str, str]:
    if mode == QIcon.Mode.Disabled:
        return {
            "o": COLORS["disabled"],
            "i": COLORS["disabled"],
            "f": COLORS["page"],
            "F": COLORS["page"],
            "h": COLORS["highlight"],
            "H": COLORS["rule"],
            "w": COLORS["rule"],
            "g": COLORS["disabled"],
            "G": COLORS["rule"],
            "y": COLORS["rule"],
            "Y": COLORS["highlight"],
            "r": COLORS["disabled"],
            "R": COLORS["rule"],
            "b": COLORS["disabled"],
            "B": COLORS["rule"],
        }
    if tone == "light":
        cream = COLORS["primary_text"]
        soft = COLORS["wood_lip"]
        return {
            "o": cream,
            "i": cream,
            "f": cream,
            "F": cream,
            "h": cream,
            "H": cream,
            "w": soft,
            "g": cream,
            "G": cream,
            "y": soft,
            "Y": cream,
            "r": cream,
            "R": cream,
            "b": cream,
            "B": cream,
        }
    if tone == "muted":
        ink = COLORS["muted"]
        mid = COLORS["rule_strong"]
        return {
            "o": ink,
            "i": ink,
            "f": COLORS["paper"],
            "F": COLORS["highlight"],
            "h": COLORS["highlight"],
            "H": COLORS["highlight"],
            "w": mid,
            "g": ink,
            "G": mid,
            "y": mid,
            "Y": COLORS["highlight"],
            "r": ink,
            "R": mid,
            "b": ink,
            "B": mid,
        }
    if tone == "accent":
        return {
            "o": COLORS["accent_text"],
            "i": COLORS["accent_text"],
            "f": COLORS["paper"],
            "F": COLORS["accent_soft"],
            "h": COLORS["accent_soft"],
            "H": COLORS["accent_rule"],
            "w": COLORS["accent"],
            "g": COLORS["accent"],
            "G": COLORS["accent_rule"],
            "y": COLORS["accent"],
            "Y": COLORS["accent_soft"],
            "r": COLORS["accent"],
            "R": COLORS["accent_rule"],
            "b": COLORS["accent"],
            "B": COLORS["accent_soft"],
        }
    if tone == "warning":
        return {
            "o": COLORS["gold_ink"],
            "i": COLORS["warning"],
            "f": COLORS["paper"],
            "F": COLORS["warning_soft"],
            "h": COLORS["wood_lip"],
            "H": COLORS["wood_lip"],
            "w": COLORS["gold"],
            "g": COLORS["gold"],
            "G": COLORS["wood_lip"],
            "y": COLORS["gold"],
            "Y": COLORS["wood_lip"],
            "r": COLORS["warning"],
            "R": COLORS["gold"],
            "b": COLORS["gold"],
            "B": COLORS["wood_lip"],
        }
    if tone == "success":
        return {
            "o": COLORS["primary_border"],
            "i": COLORS["primary"],
            "f": COLORS["paper"],
            "F": COLORS["success_soft"],
            "h": COLORS["success_rule"],
            "H": COLORS["success_rule"],
            "w": COLORS["primary"],
            "g": COLORS["primary"],
            "G": COLORS["success_rule"],
            "y": COLORS["primary"],
            "Y": COLORS["success_soft"],
            "r": COLORS["primary"],
            "R": COLORS["success_rule"],
            "b": COLORS["primary"],
            "B": COLORS["success_soft"],
        }

    # Default warm Stardew studio palette
    outline = COLORS["text"] if mode in (QIcon.Mode.Active, QIcon.Mode.Selected) else COLORS["wood_outer"]
    return {
        "o": outline,
        "i": COLORS["cedar_dark"],
        "f": COLORS["paper"],
        "F": COLORS["highlight"],
        "h": COLORS["paper"],
        "H": COLORS["gold_soft"],
        "w": COLORS["cedar_mid"],
        "g": COLORS["primary"],
        "G": COLORS["success_rule"],
        "y": COLORS["gold"],
        "Y": COLORS["wood_lip"],
        "r": COLORS["accent"],
        "R": COLORS["accent_rule"],
        "b": "#558eb8",
        "B": "#9ed3e6",
    }


def _paint_rows(
    painter: QPainter,
    rows: tuple[str, ...],
    palette: dict[str, str],
    cell: int,
    origin_x: int,
    origin_y: int,
) -> None:
    colors = {code: QColor(value) for code, value in palette.items()}
    for y, row in enumerate(rows):
        for x, code in enumerate(row):
            color = colors.get(code)
            if color is not None:
                painter.fillRect(origin_x + x * cell, origin_y + y * cell, cell, cell, color)


def _render_matrix(
    rows: tuple[str, ...],
    palette: dict[str, str],
    size: int,
    dpr: float = 1.0,
) -> QPixmap:
    logical = max(6, int(size))
    dpr_f = round(max(1.0, float(dpr)), 2)
    physical = max(1, int(round(logical * dpr_f)))
    grid_h = len(rows)
    grid_w = len(rows[0]) if grid_h else 1
    grid = max(grid_w, grid_h)

    if physical >= grid:
        cell = physical // grid
        offset_x = (physical - grid_w * cell) // 2
        offset_y = (physical - grid_h * cell) // 2
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        _paint_rows(painter, rows, palette, cell, offset_x, offset_y)
        painter.end()
        pixmap.setDevicePixelRatio(dpr_f)
        return pixmap

    base = QImage(grid_w, grid_h, QImage.Format.Format_ARGB32_Premultiplied)
    base.fill(Qt.GlobalColor.transparent)
    painter = QPainter(base)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    _paint_rows(painter, rows, palette, 1, 0, 0)
    painter.end()
    scaled = base.scaled(
        physical,
        physical,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    pixmap = QPixmap.fromImage(scaled)
    pixmap.setDevicePixelRatio(dpr_f)
    return pixmap


def event_icon_pixmap(
    name: str,
    size: int = 16,
    *,
    tone: str = "default",
    dpr: float = 1.0,
) -> QPixmap:
    """Return a cached pixel-art ``QPixmap`` for ``name`` at ``size`` logical pixels."""
    if name not in _ICON_MATRICES:
        raise ValueError(f"Unknown event icon: {name!r}")
    logical = max(8, int(size))
    dpr_f = round(max(1.0, float(dpr)), 2)
    key = ("event_pixmap", name, logical, tone, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    rows = _ICON_MATRICES[name]
    palette = _palette_for(QIcon.Mode.Normal, tone)
    pix = _render_matrix(rows, palette, logical, dpr_f)
    if len(_PIXMAP_CACHE) >= _MAX_PIXMAP_CACHE:
        _PIXMAP_CACHE.clear()
    _PIXMAP_CACHE[key] = pix
    return pix


def event_icon(name: str, size: int = 16, *, tone: str = "default") -> QIcon:
    """Return a cached 16x16 Stardew-palette pixel ``QIcon`` for Heart Events Studio.

    Supported core names: ``play``, ``pause``, ``prev``, ``next``, ``camera``,
    ``dialogue``, ``walk``, ``pose``, ``prop``, ``choice``, ``scene``, ``music``,
    ``gift``, ``clock``, ``calendar``, ``sparkle``, ``wrench``, ``warning``,
    ``check``, ``plus``, ``more``, ``eye``, ``expand``, ``kiss``, ``book``,
    ``palette``, ``code`` (plus utility icons ``stop``, ``rewind``,
    ``fast_forward``, ``lock``, ``star``, ``search``, ``rain``, ``sunset``,
    ``cooking``, ``saloon``, ``lighting``, ``folder``, ``copy``, ``trash``,
    ``error``, ``info``).
    """
    if name not in _ICON_MATRICES:
        raise ValueError(f"Unknown event icon: {name!r}")
    logical = max(8, int(size))
    key = ("event_icon", name, logical, tone, _colors_fingerprint())
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    rows = _ICON_MATRICES[name]
    icon = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected, QIcon.Mode.Disabled):
        palette = _palette_for(mode, tone)
        for ratio in (1.0, 2.0):
            icon.addPixmap(_render_matrix(rows, palette, logical, ratio), mode)
    if len(_ICON_CACHE) >= _MAX_ICON_CACHE:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = icon
    return icon


def status_dot_pixmap(state: str, size: int = 8, *, dpr: float = 1.0) -> QPixmap:
    """Return a crisp pixel status dot ``QPixmap`` (or null pixmap for ``empty``)."""
    normalized = (state or "empty").strip().lower()
    if normalized in ("empty", "none", ""):
        return QPixmap()
    logical = max(6, int(size))
    dpr_f = round(max(1.0, float(dpr)), 2)
    key = ("status_dot_pixmap", normalized, logical, dpr_f, _colors_fingerprint())
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached

    if normalized in ("ready", "ok", "success"):
        palette = {
            "o": COLORS["primary_border"],
            "g": COLORS["primary"],
            "H": COLORS["success_rule"],
        }
    elif normalized in ("blocked", "error"):
        palette = {
            "o": COLORS["danger_dark"],
            "g": COLORS["accent"],
            "H": COLORS["accent_rule"],
        }
    else:
        # "draft", "warn", "warning" -> warm gold/amber dot
        palette = {
            "o": COLORS["gold_ink"],
            "g": COLORS["gold"],
            "H": COLORS["wood_lip"],
        }
    pix = _render_matrix(_DOT_MATRIX, palette, logical, dpr_f)
    if len(_PIXMAP_CACHE) >= _MAX_PIXMAP_CACHE:
        _PIXMAP_CACHE.clear()
    _PIXMAP_CACHE[key] = pix
    return pix


def status_dot_icon(state: str, size: int = 8) -> QIcon:
    """Return a crisp pixel status dot ``QIcon`` for ``ready``, ``draft``, ``blocked``, or ``empty``."""
    normalized = (state or "empty").strip().lower()
    if normalized in ("empty", "none", ""):
        return QIcon()
    logical = max(6, int(size))
    key = ("status_dot_icon", normalized, logical, _colors_fingerprint())
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    icon = QIcon()
    for ratio in (1.0, 2.0):
        pix = status_dot_pixmap(normalized, logical, dpr=ratio)
        if not pix.isNull():
            icon.addPixmap(pix)
    if len(_ICON_CACHE) >= _MAX_ICON_CACHE:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = icon
    return icon
