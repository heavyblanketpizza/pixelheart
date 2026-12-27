# MEETC#TE

We’re renaming **Pixelheart** to **MEETC#TE**. While the change is underway, you’ll find the project on GitHub under `pixelheart`.

Make a new friend for Stardew Valley. MEETC#TE is a free, fan-made character studio: give your villager a name, a voice, a daily routine, favorite gifts, heart events, portraits and a home, then put them in your game and go say hello. No coding needed.

![MEETC#TE in gold pixel lettering beside Stardew Valley's Farm Computer and a cup of coffee](docs/assets/meetcute-banner.png)

> [!NOTE]
> MEETC#TE is an early fan project. Characters you make play through SMAPI and Content Patcher, and every character still deserves a test run in your own game before you share it.

## What you need

- **Stardew Valley 1.6** on your computer (Steam or GOG, on Windows, macOS or Linux). MEETC#TE reads your copy of the game to show real maps, portraits and menus. Nothing from the game is copied into MEETC#TE or your character projects.
- **SMAPI** and **Content Patcher** to *play* your character. You can create without them; MEETC#TE tells you when they're missing. Get them at [smapi.io](https://smapi.io/) and [Nexus Mods](https://www.nexusmods.com/stardewvalley/mods/1915).

## Start MEETC#TE

There's no installer yet, so MEETC#TE runs from this folder with [uv](https://docs.astral.sh/uv/getting-started/installation/) (version 0.12.16 or newer). Install uv once, then open a terminal in this folder and run:

```sh
uv sync --locked
uv run --locked python -m meetcute
```

uv downloads the right Python and everything else MEETC#TE needs.

## Your first visit

1. **MEETC#TE finds your game.** It checks the usual Steam and GOG places, including Steam libraries on external drives. The welcome screen says what it found, for example *Stardew Valley 1.6.15 found on Just for Fun*, and whether SMAPI and Content Patcher are installed. If it can't find the game, choose **Find Stardew Valley…** and point it at the game folder. If your game lives on a drive that's unplugged, MEETC#TE waits patiently and draws its own hearts and headings until you plug it back in.
2. **Choose New character** and type a name. That's it: MEETC#TE saves them in `Documents/MEETC#TE/<their name>/` for you, and keeps saving every change as you work.
3. **Follow the project checklist.** The **Overview** page shows completed steps, a *Next up* suggestion and anything that still needs fixing.

MEETC#TE keeps to warm white and black pixel lines, so the portraits, sprites and rooms you make carry the color. The hearts and heading lettering come from your installed game. Long writing sessions are easier on the eyes with **View → Easier-to-read text**, which keeps the pixel frames but uses a plain font.

## The eight steps

| Step | What you do there |
| --- | --- |
| **About them** | Name, birthday, personality, where they live, and whether they're open to romance |
| **Conversations** | Everyday dialogue, reactions to your story and gifts, and married life |
| **Daily routine** | Where they go each day, and how that changes with seasons, weather and marriage |
| **Gifts** | What they love, like, feel neutral about, dislike and hate |
| **Heart events** | The scenes at 2, 4, 6, 8, 10 and 14 hearts, staged on real maps from your game |
| **Portraits & sprites** | Their portrait expressions, walking sprites, and seasonal outfits, uploaded or painted in layers |
| **Home** *(optional)* | Their home before marriage, and their spouse room and patio after |
| **Play in Stardew** | Check everything, put them in your game, and keep playtest notes |

## Write their voice

On **Conversations**, choose when a line is said in plain words. It might be the first time you meet, on summer Thursdays once you're friends, or at the Saloon on Fridays. The game's own key is shown underneath for modders. Put the cursor in a box and choose **Happy**, **Sad**, **Love** or another feeling to change their portrait. **New box** continues in the next dialogue box and **Farmer's name** greets the player by name. The preview shows each box with their portrait and name. Line breaks are approximate because the game measures its own font.

## Choose gift tastes and write replies

Hover over a gift to read its description and see whether it comes from the base game or a mod. **View → Find Stardew Valley…** connects the local game for base descriptions. When importing a modded item list, run `patch export Data/Objects` and optionally `patch export Strings/Objects` in the SMAPI console. Keep the two JSON files together so the editor can resolve translated descriptions.

In **Gifts**, search all groups or filter by item type. Each ordinary gift appears once. Acorn starts in **Dislike**. Drag it to **Love**, or select it and click **Love**. A sparkle marks your choice. **Neutral** sets a personal preference. **Reset to defaults** sends Acorn back to **Dislike**. **Presets** previews the changes and keeps your personal choices.

Use Cmd-click on Mac or Ctrl-click on Windows and Linux to select several gifts. With the list focused, press **1** for Love, **2** for Like, **3** for Dislike, **4** for Hate, **0** for Neutral or **Delete** to reset.

In **Conversations → Gift reactions**, pick a taste, a birthday reaction, or a specific item. For instance, write a general Love reply and give Acorn a line of its own. The Acorn line takes priority on ordinary days. Stardrop Tea has a fixed effect but can still have its own reply.

**Add alternative** gives them another possible response. Stardew selects one whole reply for the week, so giving the same item twice that week can produce the same line. Birthday alternatives rotate each year. **New box** continues the current reply. Existing lines stay available in this tab, including imported game keys.

## Plan their day

On **Daily routine**, each stop has a time, a place and a spot to stand. Times read like the game's clock, from 6:00 AM to 2:00 AM. Select a stop to see its place (a map from your game, a map you supplied, or a room you designed in Home) with every stop there numbered and joined in order, drawn with your character's walking sprite. Click a tile to move the stop there or drag it, and use the arrows under the map to choose which way they face. **Conditional routines** work the same way.

## Start from a villager

Stuck on a blank page? Borrow a starting point from any villager in your game:

- **Conversations → Load dialogue template…** loads everything a villager says, like Haley's or Harvey's lines, so you can rewrite it in your character's voice.
- **Portraits & sprites → Add art → From my game…** shows a villager's portraits and walking sprites as a reference, or as starting artwork to paint over.

These read straight from your installed game. There are no console commands and no files to copy. (Want to start from a *modded* villager instead? Both windows have an **Advanced** option for Content Patcher exports.)

## Design and check outfits

Open **Portraits & sprites** and select an outfit. Each seasonal outfit and Beach can have its own portraits, sprites, or both. Unassigned artwork follows Default. Choose **Create outfit** to copy sheets from another look. Painting an inherited sheet creates an independent copy for the outfit you selected.

- In **Gallery**, select a thumbnail or jump to a number or name. Use **Sheet** to see exact rows and columns, zoom in, and check pairs of adjacent frames. **Focus** folds the sidebars.
- Select **Play** beside a walk or a known action. **Animations** lists sequences and their sources. You can assemble a temporary preview with custom timings. Previewing a sequence does not add it to the game.
- Use **Compare** to see an outfit, another version, or a PNG beside the selection. Changing the export version opens a comparison first. Check the removed frames before accepting a shorter sheet.
- **Looks good** and **Flag** track reviews in this project. **Review artwork** shows which files the six looks use, which checks failed, and what still needs a playtest. **More → Kiss pose and direction** lets you explicitly set the kiss mapping for romance outfits.

Assigning artwork to **Beach** makes the character eligible for visits to the unlocked Ginger Island resort. Clear **Resort visits** to keep the art while disabling visits. Write a greeting in **Conversations → At the island resort**. When visits are enabled and there is no custom greeting, the pack includes a simple fallback. You can use a shorter Beach sprite sheet with just the sixteen walking frames.

## Paint your own pixels

Select **Paint pose** or **Paint face** to open the selected cell, or choose **Add art → Draw new** for a blank sheet. The pixel painter has layers with transparency, undo and redo, selections, mirror drawing, onion skin, a live game-size preview, and a faded reference layer you can trace. Only the finished, flattened PNG goes into the game; your layers stay in the project for next time. Your own map and Home tilesheets can be painted the same way.

You can also [generate sheets in the AI designer](#generate-pixel-art-in-chat) or upload finished PNGs. Use art you made or have permission to use.

### High-definition portraits

Upload one PNG with two columns of square expressions and at least three complete rows. The standard expression size is 64 × 64 pixels. HD expressions can use whole multiples of 64, such as 128, 256 or 512 pixels per side. A 1024 × 2560 sheet contains ten 512 × 512 expressions. Each PNG must fit within 5 MiB and 4,194,304 pixels.

Keep the original HD sheet selected in **Portraits & sprites**. MEETC#TE exports the selected PNG unchanged, detects the scale of each outfit independently and registers HD sheets with Content Patcher. A standard portrait sheet needs no extra portrait mod.

For a pack with HD portraits, install [Scale Up Unofficial by Arborsm](https://www.nexusmods.com/stardewvalley/mods/36813) **2.7.0 or later** in your Stardew Valley `Mods` folder alongside Content Patcher. **Play in Stardew** checks the dependency. Anyone you share the pack with needs the same mod. Launch through SMAPI and check expressions in dialogue, including any seasonal and island looks. The mod maps each expression to the usual dialogue box at its original resolution.

## Design with AI (optional)

Open **View → Set up AI designer…** to choose a provider. The quick start in the designer panel uses Google Gemini 4 Neon with XHigh thinking.

| Provider | Key or server |
| --- | --- |
| Google Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |
| Anthropic Claude | `ANTHROPIC_API_KEY` |
| OpenAI Responses API | `OPENAI_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |
| Local model server | An OpenAI-compatible address such as `http://localhost:8080/v1` for llama.cpp or MLX |

Leave the key field blank to use the environment variable. Keys you enter in the app are saved in plain text on this computer.

Setup loads models from the selected provider when you open it with a key or saved server address. **Refresh models** checks again. Pick a model that supports tool calling, or type its ID if the list is unavailable. Refreshing sends no character text and keeps your current model selection.

**Thinking** or **Reasoning** shows the selected model’s effort options. **Auto** lets the provider choose. You can change effort in the panel without clearing the chat.

For direct OpenAI and Gemini connections, the provider’s own list determines which models appear. If that list omits effort levels, setup reads [OpenRouter’s public model catalog](https://openrouter.ai/api/v1/models) once per refresh and matches model IDs and dated versions locally. This lookup requires no OpenRouter account and sends no API key, selected model ID, or character text. Chat and tool calls still go directly to OpenAI or Google.

OpenRouter’s levels are suggestions. The designer filters out known incompatible choices and gives the direct API’s metadata priority. If the public catalog is unavailable, the designer uses saved levels for the selected model or built-in defaults. Choose **Auto** if a provider rejects an effort.

A new chat suggests ideas inside the empty message field based on the character and the page you’re editing. Press **Tab** or click **Use idea** to edit a suggestion before sending. Chat sends character text to the selected provider. The designer can help with identity, dialogue, routines, gifts, and heart events. You can undo its edits, and the project marks AI-written dialogue. **Stop** interrupts a reply and **New chat** clears the conversation.

### Generate pixel art in chat

With a direct OpenAI or Google connection, ask the designer to “Generate a portrait sheet and walking sprites for Mira, a tailor with round glasses and a green velvet coat.” For a seasonal outfit, ask for a winter sprite sheet or a beach portrait sheet.

| Chat example | Default image model | Image setting |
| --- | --- | --- |
| GPT-6.3 Astra | `gpt-image-2.5-sunburst` | [Image quality](https://developers.openai.com/api/docs/guides/image-generation#size-and-quality-options) |
| Gemini 4 Neon | `gemini-nano-banana-3` | [Image thinking](https://aistudio.google.com/docs/image-generation#thinking-levels) |

**View → Set up AI designer…** lets you refresh the image model list or enter an ID. The **Images** row in chat changes the model and its quality or thinking level without clearing the conversation. **Auto** uses the image model’s default. Choose **Off** to disable images and keep chatting.

Image requests use the same provider and API key as chat. Your account needs image access and may incur additional charges for each image, including regenerations. The image model receives a visual description and layout instructions. Your existing PNGs stay on your computer.

MEETC#TE automatically pixelates each result on your computer before preview. It samples the artwork at game resolution, limits the image to 64 visible colors shared across all frames and makes each pixel fully solid or clear. Portraits use 64×64 pixels per expression and sprites use 16×32 per pose. Regeneration runs the same steps. Uploads and paintings stay unchanged.

1. Choose **Review all frames** on a preview to inspect expressions, play the walk cycle and check alignment. For romanceable characters, check the kiss and wedding poses too. The app checks dimensions and required cells, but the artwork may still need corrections.
2. **Regenerate** makes a fresh image from that description. **Edit prompt** puts the description in the message field for you to revise before sending.
3. **Apply to character** saves the sheet to the chosen appearance and selects it for export. You can undo this or switch back to a previous upload or painting under **Portraits & sprites**. Use **Paint face** or **Paint pose** for pixel edits. Unapplied previews disappear when you clear the chat or change projects.

For **Home**, try “Generate sage wallpaper and oak flooring, plus a matching decorative bookcase.” This requests two images. Use **Review pixel art** to inspect how the tiles repeat or how the furniture looks against transparency.

- **Use finishes in Home** adds 16×48 wallpaper and 32×32 flooring under **Walls & floors**. A blank residence starts with both finishes. In a residence with an existing finish library, choose a swatch and click a room. Imported maps and custom painted tilesheets keep their own editing workflow.
- **Add furniture to Home** puts a 32×32 decoration in **Furnish**. Click a clear 2×1 spot to place it in the residence or spouse room. Placed decorations export with the character. They have one view and no interactive behavior.

### For other AI agents

The designer’s character editing tools can serve an AI agent outside MEETC#TE, such as Claude Code or Claude Desktop, through the Model Context Protocol (MCP). Image generation is available only in the app. Close the character in MEETC#TE first because the app saves automatically and would overwrite what the agent writes. Then give the agent this command, run from the MEETC#TE folder, with the path to the character's folder or its `character.json`.

```bash
uv run --locked python -m meetcute_designer.mcp --project "$HOME/Documents/MEETC#TE/Mira"
```

For Claude Code, the same server as an entry in `.mcp.json` (Claude Desktop's `claude_desktop_config.json` takes the same shape):

```json
{
  "mcpServers": {
    "meetcute": {
      "command": "uv",
      "args": ["run", "--locked", "--directory", "/absolute/path/to/checkout",
               "python", "-m", "meetcute_designer.mcp",
               "--project", "/Users/you/Documents/MEETC#TE/Mira"]
    }
  }
}
```

Every change the agent makes is saved to the character at once, and the dialogue it writes is marked as AI-written with the agent's name. Open the character in MEETC#TE afterwards to look it over and run **Check & export**.

## Play in Stardew

1. Open **Play in Stardew → Check & export**, fix anything it lists, and choose **Export for Stardew…**.
2. Open **Put in game & playtest** and install. MEETC#TE suggests your game's Mods folder and only ever replaces its own earlier copy of this character; your other mods are left alone.
3. Start Stardew Valley through SMAPI, meet your character, and tick off the playtest checklist.

Only heart events marked ready go into the game. Unfinished drafts stay safely in your project.

## Keeping your characters safe

- New libraries live in `Documents/MEETC#TE/`. The welcome screen also lists characters in an existing `Documents/Pixelheart/` library. If that is your only library, new characters are saved there too. Back up your library folder to keep everything, including imported artwork and homes.
- MEETC#TE saves each change a moment after you make it. The top of the window says **All changes saved**, or explains what couldn't be saved. **File → Save automatically** turns this off if you'd rather save yourself.
- **File → Save a copy…** saves a character somewhere else.
- **Edit → Undo / Redo** works across the whole character, including Home, and keeps working after MEETC#TE saves.
- Keep a character's internal name the same once you've used them in a save file.

## License

Free for personal, noncommercial modding under the [MEETC#TE Source-Available License 1.1](LICENSE). Source available, not open source. The bundled Pixelify Sans font is under the SIL Open Font License (see `meetcute/resources/fonts/OFL.txt`).

Stardew Valley is by **ConcernedApe**. MEETC#TE is an unofficial fan tool, unaffiliated with and unendorsed by ConcernedApe.
