# MEETC#TE

Make a new friend for Stardew Valley. MEETC#TE is a free, fan-made character studio: give your villager a name, a voice, town relationships, a daily routine, festivals, favorite gifts, signature items, heart events, mailbox letters, quests, portraits, and a home, then put them in your game and go say hello. No coding needed.

![MEETC#TE in gold pixel lettering beside Stardew Valley's Farm Computer and a cup of coffee](docs/assets/meetcute-banner.png)

> [!NOTE]
> MEETC#TE is a fan-made project (hosted on GitHub under the `pixelheart` repository). Characters you make play through SMAPI and Content Patcher, and every character still deserves a test run in your own game before you share it.

## What you need

- **Stardew Valley 1.6** on your computer (Steam or GOG, on Windows, macOS, or Linux). MEETC#TE reads your copy of the game to show real maps, portraits, and menus. Nothing from the game is copied into MEETC#TE or your character projects.
- **SMAPI 4+** and **Content Patcher 2.9+** to *play* your character. You can create without them; MEETC#TE tells you when they're missing. Get them at [smapi.io](https://smapi.io/) and [Nexus Mods](https://www.nexusmods.com/stardewvalley/mods/1915).

## Start MEETC#TE

There's no installer yet, so MEETC#TE runs from this folder with [uv](https://docs.astral.sh/uv/getting-started/installation/) (version 0.12.16 or newer). Install uv once, then open a terminal in this folder and run:

```sh
uv sync --locked
uv run --locked python -m meetcute
```

uv downloads the right Python and everything else MEETC#TE needs.

## Your first visit

1. **MEETC#TE finds your game.** It checks the usual Steam and GOG places, including Steam libraries on external drives. The welcome screen says what it found, for example *Stardew Valley 1.6.15 found*, and whether SMAPI and Content Patcher are installed. If it can't find the game, choose **Find Stardew Valley…** and point it at the game folder. If your game lives on an external drive that's unplugged, MEETC#TE waits patiently and draws its own hearts and headings until you plug it back in.
2. **Choose New character** and type a name (or start from a starter archetype). MEETC#TE saves them in `Documents/MEETC#TE/<their name>/` for you, and keeps saving every change as you work.
3. **Follow the project checklist.** The **Overview** page shows completed steps, a *Next up* suggestion, and anything that still needs fixing. Jump between all ten workspace sections with `Ctrl+1` through `Ctrl+9` and `Ctrl+0`.

MEETC#TE keeps to warm cream, cedar, and crisp pixel lines so the portraits, sprites, maps, and rooms you make carry the color. Long writing sessions are easier on the eyes with **View → Easier-to-read text**, which keeps the pixel frames while using a plain font.

## The nine steps

| Step | What you do there |
| --- | --- |
| **About them** | Name, birthday, personality, home location, romance setting, and **Social circle** (`FriendsAndFamily` town connections) |
| **Conversations** | Unified plain-text composer for Everyday dialogue, Story reactions, Marriage dialogue, Gift reactions, and **Movies** tastes & theater snacks |
| **Daily routine** | **Daily & rules** schedules, **Festivals** (Year 1 & Year 2 map staging, Flower Dance, Winter Star, and passive festivals), and **Special days** |
| **Gifts** | **Gift tastes** (vanilla & modded items) and **Signature items & recipes** (16×16 custom items and cooking or crafting recipes) |
| **Heart events** | 5-step guided cutscene studio with real maps, **Animation Studio**, **Event Art Library**, custom event outfits, animated props/FX, private cutscene sets, and live SMAPI reload |
| **Letters & quests** *(optional)* | **Mailbox letters** with live parchment preview and **Quests** with live journal card preview |
| **Portraits & sprites** | Portrait expressions (standard and HD), walking sprites, and seasonal or beach outfits, uploaded or painted in layers |
| **Home** *(optional)* | Their home before marriage, plus their spouse room, spouse patio, and custom furniture |
| **Play in Stardew** | **Check & export**, **Put in game & playtest**, and the **Smart SMAPI Log Analyzer** with clickable *Fix in studio* jumps |

## About them & Social circle

Set your character's name, birthday, occupation, bio, home tile, and whether they're open to romance on **About them → Profile**.

Open **About them → Social circle** to connect them to Pelican Town villagers (or custom companions). Choose **Friend** so Stardew uses their name naturally in gossip, or pick a bare relation noun like `mentor`, `rival`, or `neighbor` with a live `"Did you know that my …"` preview that catches grammar slips automatically. Checked links export directly to Stardew 1.6's `FriendsAndFamily`.

## Write their voice & Movies

Every writing surface in **Conversations** uses one plain-text composer with live wooden dialogue-box previews—no raw Stardew control codes required unless you check **Show Stardew codes**:

- Pick expressions from your character's real portrait frames, and insert `{Farmer}`, hearts (`♥`), gendered wording, **Next box**, or **Next talk** with one click.
- **Everyday dialogue**, **Story reactions**, **Marriage dialogue** (including engagement lines), and **Gift reactions** live together under **Conversations**.
- Open **Conversations → Movies** to set tastes (`Love`, `Like`, `Dislike`, `Decline`) across all 8 Stardew Valley movies, write Before / During / After screening lines with scene cues and emotes, set movie invitation and spouse invite lines, and pick loved, liked, or disliked theater snacks across all 24 concessions and 13 flavor tags.

## Plan their day, festivals & special days

On **Daily routine**, switch cleanly across three studio modes backed by real maps from your game:

- **Daily & rules:** Place numbered walking stops on the map, drag tiles, check walkability, preview custom animations, and add seasonal, rainy, Green Rain, or post-marriage rules.
- **Festivals:** Stage your character on Year 1 and Year 2 festival maps with vanilla villager crowd ghosts visible, check Flower Dance (`Auto` romance eligibility) and Feast of the Winter Star rules and dialogue, and author passive festivals (Night Market, Desert Festival, Trout Derby, SquidFest).
- **Special days:** Author Green Rain (Year 1, Year 2, day after), Ginger Island Resort occasions, and spouse patio dialogue in one place with live dialogue previews.

## Choose gift tastes & craft signature items

Open **Gifts → Gift tastes** to search, filter, and drag vanilla or imported modded items across **Love**, **Like**, **Neutral**, **Dislike**, and **Hate**. Hover over an item to read its description. Use Cmd-click on Mac or Ctrl-click on Windows and Linux to select several gifts, then press **1** for Love, **2** for Like, **3** for Dislike, **4** for Hate, **0** for Neutral, or **Delete** to reset.

Open **Gifts → Signature items & recipes** to create custom 16×16 Stardew Valley items (teas, dishes, keepsakes, or crafts):

- Paint a 16×16 icon directly in the layered Pixel Painter, import a PNG, or generate one with AI.
- Set sell price, edibility, optional food/drink buffs, and click once to wire the item into your character's Loved gifts.
- Attach an optional **Cooking** or **Crafting** recipe. Choosing **Delivered by mailbox letter** avoids Stardew's auto-mail trap and lets you click **Create unlock letter** to jump straight into **Letters & quests** with the recipe attached.

## Direct Heart events

Open **Heart events** to browse milestones (0 through 14 hearts plus Special) and step into the **5-step guided studio**:

1. **When & where:** Pick triggers, location, weather, time window, and prerequisites—or create a private cutscene set.
2. **Cast & stage:** Place actors on walkable map tiles, choose music and lighting mood, and assign custom event outfits.
3. **Dialogue:** Write expressive lines, 3-option quick replies, branching story paths, and multi-scene cuts in plain text.
4. **Action & animation:** Choreograph walks, facings, camera pans, emotes, animated props/FX, custom animation clips from **Animation Studio**, and romantic moments.
5. **Watch & finish:** Preview the sequence, configure ending rewards (friendship, custom items, or mailbox letters), check readiness, and test live in Stardew Valley with **SMAPI hot-reload**.

All reusable clips, outfits, props, cameos, and cutscene sets live in the **Event Art Library** and export cleanly with your mod.

## Letters & quests *(optional)*

Open **Letters & quests** to give your character a voice in the player's mailbox and journal:

- **Mailbox letters:** Write in plain text with `{Farmer}` and heart chips while watching a live Stardew parchment preview across all five official letter backgrounds and ten ink colors (with automatic contrast checks). Deliver letters at friendship hearts, after a heart event, on a season and day, or manually from a Heart Event ending, with one structured attachment (an item, cooking or crafting recipe, gold, or a quest).
- **Quests:** Build Stardew 1.6 journal quests (delivery, location, crafting, harvest, social, or story milestones) with a live wooden journal card preview, mandatory hand-in dialogue for deliveries, and one-click links to create a starting mailbox letter.

## Start from a villager

Stuck on a blank page? Borrow a starting point from any villager in your game:

- **Conversations → Load dialogue template…** loads a villager's lines so you can rewrite them in your character's voice.
- **Portraits & sprites → Add art → From my game…** shows a villager's portraits and walking sprites as a reference or starting sheet.

These read straight from your installed game with no console commands and no copied game files.

## Portraits, sprites & HD art

Open **Portraits & sprites** to manage Default, seasonal (`Spring`, `Summer`, `Fall`, `Winter`), and `Beach` outfits. Paint cells directly in the layered Pixel Painter (with transparency, mirror drawing, onion skin, and live game-size preview), compare versions side by side, preview walks and animations, and check frame marks before export.

### High-definition portraits

Upload a PNG with two columns of square expressions and at least three complete rows in whole multiples of 64 px (such as 128, 256, or 512 px per side, within 5 MiB and 4,194,304 pixels). Keep the original HD sheet selected; MEETC#TE detects the scale of each outfit independently and registers HD sheets automatically. Packs with HD portraits require [Scale Up Unofficial by Arborsm](https://www.nexusmods.com/stardewvalley/mods/36813) **2.7.0 or later** alongside Content Patcher.

## Home *(optional)*

Open **Home** to design your character's residence, spouse room, and spouse patio, place furniture from the catalogue, or paint custom tilesheets and decorative pieces. Designed interiors use the companion **MEETC#TE Interiors** mod, which **Play in Stardew** checks automatically.

## Design with AI (optional)

Open **View → Set up AI designer…** (or press `Ctrl+Shift+A`) to co-create with an AI assistant docked right beside your workspace. Every change lands as a clickable receipt and a single **Edit → Undo** step.

| Provider | Key or server |
| --- | --- |
| Google Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |
| Anthropic Claude | `ANTHROPIC_API_KEY` |
| OpenAI Responses API | `OPENAI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| Local model server | An OpenAI-compatible address such as `http://localhost:8080/v1` for llama.cpp or MLX |

Leave the key field blank to use the environment variable. Keys entered in the app are saved in plain text on this computer.

- **Live workspace awareness:** The designer always sees which section, tab, heart event step, festival, letter, quest, or custom item you are editing—and updates **contextual quick prompt chips** to match.
- **Full-studio tools & map walkability checks:** Slim tools let the AI update profile & Social circle, Conversations & Movies, Daily routines & Festivals (checking live map walkability and crowd collisions), Gifts & 16×16 Signature items, Heart Events (5-step stage, script, direction, and event assets), Letters & Quests, and run read-only voice & coverage audits.
- **Thinking / Reasoning controls:** Switch reasoning effort in place without clearing chat. **Stop** interrupts a turn and **New chat** starts fresh.

### Generate pixel art in chat

With a direct OpenAI or Google connection, ask the designer to generate pixel art directly in chat—including character portrait and walking sprite sheets, seasonal or beach outfits, Home wallpaper/flooring and decorative furniture, Heart Event outfits/props/cameos, and **16×16 signature item icons**:

| Chat example | Default image model | Image setting |
| --- | --- | --- |
| GPT-6.3 Astra | `gpt-image-2.5-sunburst` | [Image quality](https://developers.openai.com/api/docs/guides/image-generation#size-and-quality-options) |
| Gemini 4 Neon | `gemini-nano-banana-3` | [Image thinking](https://aistudio.google.com/docs/image-generation#thinking-levels) |

Image requests use your chat provider and API key and may incur extra charges. MEETC#TE pixelates every result locally before preview so you can review frames, regenerate, edit the prompt, or apply the sprite in one undoable step. Choose **Off** in the **Images** bar to keep chatting without image generation.

### For other AI agents (MCP)

The designer's character-editing tools can also serve an external AI agent such as Claude Code or Claude Desktop through the Model Context Protocol (MCP). Image generation is available only inside the desktop app. Close the character in MEETC#TE first so autosave does not conflict, then point your MCP client at the character folder:

```bash
uv run --locked python -m meetcute_designer.mcp --project "$HOME/Documents/MEETC#TE/Maren"
```

```json
{
  "mcpServers": {
    "meetcute": {
      "command": "uv",
      "args": ["run", "--locked", "--directory", "/absolute/path/to/checkout",
               "python", "-m", "meetcute_designer.mcp",
               "--project", "/Users/you/Documents/MEETC#TE/Maren"]
    }
  }
}
```

Every change saves immediately and marks AI-written lines clearly. Open the character in MEETC#TE afterwards to review and export.

## Play in Stardew & Smart SMAPI Log Analyzer

1. Open **Play in Stardew → Check & export**, click any flagged item to jump straight to its editor, and choose **Export & install to Stardew** (or **Export for Stardew…** for a portable ZIP).
2. Open **Put in game & playtest** to track your in-game checklist. MEETC#TE only ever replaces its own earlier copy of this character in your `Mods` folder; your other mods stay untouched.
3. Launch Stardew Valley through SMAPI. When you return to MEETC#TE, the **Smart SMAPI Log Analyzer** automatically scans `SMAPI-latest.txt` for your character's patches and turns Content Patcher or Stardew errors into plain-English cards with clickable **Fix in studio →** links that jump directly to the exact letter, quest, festival, movie, custom item, routine stop, or heart event step.

Only heart events marked ready go into the game. Unfinished drafts stay safely in your project.

## Keeping your characters safe

- New libraries live in `Documents/MEETC#TE/` (existing `Documents/Pixelheart/` libraries also appear on the welcome screen). Back up your library folder to keep everything, including custom items, event assets, artwork, and homes.
- MEETC#TE saves each change automatically a moment after you make it. **File → Save automatically** lets you switch to manual saving.
- **File → Save a copy…** creates a portable copy of a character in another folder.
- **Edit → Undo / Redo** works across the entire character—including AI edits, custom items, letters, quests, and Home—and keeps working after saves.
- Keep a character's internal name the same once you've used them in a Stardew Valley save file.

## License

Free for personal, noncommercial modding under the [MEETC#TE Source-Available License 1.1](LICENSE). Source available, not open source. The bundled Pixelify Sans font is under the SIL Open Font License (see `meetcute/resources/fonts/OFL.txt`).

Stardew Valley is by **ConcernedApe**. MEETC#TE is an unofficial fan tool, unaffiliated with and unendorsed by ConcernedApe.
