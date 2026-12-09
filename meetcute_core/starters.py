"""Joyful Stardew-authentic starter archetypes for new MEETC#TE characters.

Every archetype uses an open birthday (no vanilla NPC birthday or festival),
vanilla item IDs from the bundled catalog, real Stardew locations, and valid
portrait expressions so a newly created character can be edited and exported
with zero structural blockers other than portrait and sprite artwork.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
import uuid

from .library import internal_name_for
from .projects import new_project
from .romance import new_romance_events


@dataclass(frozen=True)
class StarterArchetype:
    """An immutable character archetype used to seed a fresh project."""

    id: str
    name: str
    summary: str
    tagline: str = ""
    occupation: str = ""
    bio: str = ""
    season: str = "spring"
    day: int = 1
    manners: str = "neutral"
    social_anxiety: str = "neutral"
    optimism: str = "neutral"
    home_map: str = "Town"
    home_x: int = 32
    home_y: int = 62
    dialogues: tuple[tuple[str, str], ...] = ()
    schedule: tuple[tuple[str, str, int, int, str, str], ...] = ()
    gifts: Mapping[str, tuple[str, ...]] = MappingProxyType({})
    gift_reactions: Mapping[str, str] = MappingProxyType({})
    engagement_dialogue: tuple[str, ...] = ()

    @property
    def description(self) -> str:
        return self.summary


STARTERS: list[StarterArchetype] = [
    StarterArchetype(
        id="blank",
        name="Blank canvas",
        summary="Start fresh with an empty notebook, a simple greeting, and one morning stop in Pelican Town.",
    ),
    StarterArchetype(
        id="baker",
        name="Cozy Baker",
        summary="A warm early-rising baker who greets the valley with fresh loaves, sweet gifts, and sunny chats.",
        tagline="Warm loaves at dawn, sweet stories by noon.",
        occupation="Village Baker",
        bio=(
            "Up before the rooster crows to tend a decades-old sourdough starter. "
            "Leaves warm rolls by the square and always has flour somewhere on their sleeve."
        ),
        season="fall",
        day=8,
        manners="polite",
        social_anxiety="outgoing",
        optimism="positive",
        home_map="Town",
        home_x=28,
        home_y=67,
        dialogues=(
            ("Introduction", "Oh, you must be the new farmer! Welcome to the valley, @.#$b#If you ever smell cinnamon drifting over the square, follow your nose.$h"),
            ("Mon", "Nothing starts a Monday right like crusty bread straight from the oven.#$b#Did you remember to eat breakfast before heading out, @?$h"),
            ("Tue", "I'm testing a honey-glazed brioche today.#$b#The trick is patience—dough can always tell when you're rushing it."),
            ("Wed", "Pierre always sets aside the ripest berries for my tarts.#$b#It feels good baking with whatever the valley grew that week.$h"),
            ("Thu", "Caught myself humming to the yeast jars again this morning.$u#$b#Hey, if it helps them rise, I'm not stopping!"),
            ("Fri", "Friday evenings at the Saloon are my favorite part of the week.#$b#Gus and I swap crust secrets while the music plays.$h"),
            ("Sat", "The air feels slow and golden on Saturdays.#$b#Take a breather from the fields if you can, @."),
            ("Sun", "Sundays are for feeding the starter and writing down next week's recipes.#$b#Stop by anytime if you want to taste-test a batch.$h"),
        ),
        schedule=(
            ("600", "Town", 28, 67, "down", "Open the shutters and air out the morning dough"),
            ("930", "SeedShop", 10, 20, "up", "Pick up fresh flour, sugar, and seasonal berries"),
            ("1400", "Town", 45, 70, "left", "Chat with neighbors by the town square"),
            ("1830", "Saloon", 14, 20, "right", "Trade pastry notes with Gus over evening cider"),
        ),
        gifts=MappingProxyType({
            "love": ("(O)216", "(O)221", "(O)395", "(O)340"),
            "like": ("(O)220", "(O)234", "(O)731", "(O)184"),
            "dislike": ("(O)330", "(O)152"),
            "hate": ("(O)168", "(O)92"),
        }),
        gift_reactions=MappingProxyType({
            "love": "Still warm in spirit! You really know the way to a baker's heart, @.$l",
            "like": "Ooh, I can already think of three recipes for this. Thank you!$h",
            "dislike": "Oh... I'm not sure this belongs anywhere near my kitchen.",
            "hate": "Ack! Please keep that far away from the sourdough starter.$a",
            "neutral": "How thoughtful of you to stop by with this, @.",
        }),
        engagement_dialogue=(
            "I've already sketched three different wedding cakes in my notebook, @!$l",
            "Waking up to bake for the two of us... that sounds like the sweetest life.$h",
        ),
    ),
    StarterArchetype(
        id="botanist",
        name="Forest Botanist",
        summary="A gentle field herbalist and moss collector who sketches wildflowers along Cindersap Forest and the Mountain.",
        tagline="Always pressing ferns and listening to the woods.",
        occupation="Field Herbalist",
        bio=(
            "Keeps a satchel stuffed with wax paper, magnifying lenses, and hand-drawn leaf rubbings. "
            "Knows every shady hollow in Cindersap Forest where rare mushrooms wake after rain."
        ),
        season="spring",
        day=11,
        manners="polite",
        social_anxiety="shy",
        optimism="positive",
        home_map="Forest",
        home_x=68,
        home_y=22,
        dialogues=(
            ("Introduction", "Oh! Hello there... you're @, from the old farm, right?#$b#Sorry if I startled you—I was just checking the moss on that stump.$h"),
            ("Mon", "Every Monday I start a fresh page in my field journal.#$b#The valley changes so fast if you pay attention to the little sprouts."),
            ("Tue", "Have you noticed how clover tilts toward the sun in the afternoon?#$b#I could watch a quiet meadow for hours.$h"),
            ("Wed", "I steeped a pot of green tea with wild mint before walking into town.#$b#You're always welcome to share a cup if you pass by.$h"),
            ("Thu", "Sometimes the best specimens grow right beside the footpath where nobody looks.$u#$b#You just have to crouch down and say hello."),
            ("Fri", "My sleeves are permanently stained green from fern spores.#$b#Honestly, I think it suits me.$h"),
            ("Sat", "I hike up toward the mountain lake on weekends to check the pines.#$b#The air up there smells like resin and rain."),
            ("Sun", "Pressed three new blossoms between my heaviest books today.#$b#Let me know if anything unusual pops up on your farm, @!$h"),
        ),
        schedule=(
            ("600", "Forest", 68, 22, "down", "Check the morning dew on the ferns"),
            ("1000", "Mountain", 30, 28, "up", "Catalog wild mosses along the lake trail"),
            ("1500", "Town", 32, 62, "right", "Deliver dried herbs and browse the bulletin board"),
            ("1900", "Forest", 68, 22, "left", "Press the day's leaves by lantern light"),
        ),
        gifts=MappingProxyType({
            "love": ("(O)281", "(O)595", "(O)614", "(O)Moss"),
            "like": ("(O)257", "(O)421", "(O)402", "(O)815"),
            "dislike": ("(O)167", "(O)330"),
            "hate": ("(O)168", "(O)420"),
        }),
        gift_reactions=MappingProxyType({
            "love": "Look at the color on this specimen! May I sketch it before anything else?$l",
            "like": "What a lovely find—my field notebook thanks you, @.$h",
            "dislike": "Hmm... I'm afraid this isn't quite my sort of specimen.",
            "hate": "Oh no, please be careful with that—let's keep it out of my satchel.$s",
            "neutral": "Thank you, @. I appreciate you thinking of me.",
        }),
        engagement_dialogue=(
            "I pressed a little sprig of wildflowers the moment you asked, @.$l",
            "Growing a garden and a life side by side... I can't wait to start.$h",
        ),
    ),
    StarterArchetype(
        id="angler",
        name="Tidepool Angler",
        summary="An easygoing coastal fisher and driftwood carver who spends bright days at the Beach and cozy nights at the Saloon.",
        tagline="Salt breeze, patient lines, and driftwood whittled smooth.",
        occupation="Coastal Fisher & Carver",
        bio=(
            "Knows every tide chart by heart and carves little seabirds out of sun-bleached driftwood "
            "between casts. Never turns down a steaming bowl of chowder."
        ),
        season="summer",
        day=12,
        manners="neutral",
        social_anxiety="outgoing",
        optimism="positive",
        home_map="Beach",
        home_x=38,
        home_y=22,
        dialogues=(
            ("Introduction", "Ahoy, @! Good to finally meet the new neighbor.#$b#If the farm ever gets too loud, come sit by the surf with me.$h"),
            ("Mon", "Low tide came early today—spotted two crabs arguing over a shell.$h#$b#Best entertainment in Pelican Town, if you ask me."),
            ("Tue", "Good fishing isn't about rushing. You cast, breathe, and let the water talk.#$b#Same goes for most things in life, eh @?"),
            ("Wed", "Found a smooth piece of cedar driftwood by the eastern rocks.#$b#Thinking of carving a little gull for the pier post.$u"),
            ("Thu", "Salt air does wonders for clearing your head.#$b#Though it does leave my hair looking like a kelp tangle.$h"),
            ("Fri", "Willy and I were trading stories about the big ones that got away.#$b#Mine definitely gets two inches longer every time I tell it.$h"),
            ("Sat", "If you bring a rod down to the dock this afternoon, the breeze is just right.#$b#I'll save you the lucky spot on the planks."),
            ("Sun", "Nothing beats a quiet Sunday sunset melting into the ocean.#$b#Glad you're here to see it too, @.$h"),
        ),
        schedule=(
            ("600", "Beach", 38, 22, "down", "Check the tidepools while the sand is cool"),
            ("1100", "Town", 32, 62, "up", "Stroll up from the docks to trade stories in town"),
            ("1530", "Beach", 28, 34, "down", "Cast a line off the pier and carve driftwood"),
            ("1900", "Saloon", 18, 22, "left", "Warm up with chowder at the Saloon"),
        ),
        gifts=MappingProxyType({
            "love": ("(O)727", "(O)149", "(O)155", "(O)394"),
            "like": ("(O)150", "(O)130", "(O)393", "(O)169"),
            "dislike": ("(O)330", "(O)246"),
            "hate": ("(O)168", "(O)172"),
        }),
        gift_reactions=MappingProxyType({
            "love": "Whoa, now THAT is a catch! You just made my whole tide, @!$l",
            "like": "Hey, solid pick! I can put this to good use down by the pier.$h",
            "dislike": "Huh. Not really what washes up in my favorite tidepools.",
            "hate": "Aw man, I spend half my week hauling junk like this out of the surf.$s",
            "neutral": "Appreciate it, @. Always good seeing a friendly face.",
        }),
        engagement_dialogue=(
            "Guess I found my favorite anchor right here on land, @.$l",
            "Through calm tides and stormy weather—I'm glad I'm sailing with you.$h",
        ),
    ),
    StarterArchetype(
        id="artisan",
        name="Stargazing Artist",
        summary="A dreamy painter and night-sky watcher who studies color at the Museum and paints beneath the Mountain stars.",
        tagline="Mixing twilight pigments and mapping quiet constellations.",
        occupation="Painter & Astronomer",
        bio=(
            "Grinds mineral pigments by hand and sketches constellations from the ridge above the mountain lake. "
            "Drinks far too much coffee and loses track of time whenever the sky turns indigo."
        ),
        season="winter",
        day=11,
        manners="polite",
        social_anxiety="shy",
        optimism="neutral",
        home_map="Town",
        home_x=35,
        home_y=65,
        dialogues=(
            ("Introduction", "Oh—hello, @. Forgive the paint on my fingers.#$b#The light in this valley has a way of pulling you straight to the easel.$h"),
            ("Mon", "I stayed up sketching the eastern horizon past midnight again.#$b#Good thing coffee exists, or Mondays would be strictly theoretical.$u"),
            ("Tue", "Gunther lets me study the mineral shelves at the museum.#$b#Amethyst and aquamarine hold shadows you never see in store-bought paint."),
            ("Wed", "Every season in Stardew Valley has its own undertone.#$b#Even grey rainy afternoons glow if you look closely at the puddles."),
            ("Thu", "I'm mixing a new twilight blue today.#$b#If it turns out right, I'd love to show you, @.$h"),
            ("Fri", "Sometimes a canvas refuses to cooperate until you step away and take a walk.#$b#Do fields ever feel like that?"),
            ("Sat", "The mountain lake reflects the whole night sky when the wind drops.#$b#It feels like standing between two galaxies.$h"),
            ("Sun", "Cleaning brushes, stretching linen, and listening to the quiet.#$b#Thanks for stopping to talk, @—it brightens the studio.$h"),
        ),
        schedule=(
            ("600", "Town", 35, 65, "down", "Brew dark coffee and rinse last night's brushes"),
            ("1030", "ArchaeologyHouse", 14, 10, "up", "Study old star charts and mineral color plates"),
            ("1530", "Town", 28, 67, "right", "Sketch the late-afternoon light over the square"),
            ("2000", "Mountain", 35, 22, "up", "Watch the stars rise over the mountain lake"),
        ),
        gifts=MappingProxyType({
            "love": ("(O)66", "(O)348", "(O)395", "(O)578"),
            "like": ("(O)62", "(O)60", "(O)428", "(O)253"),
            "dislike": ("(O)330", "(O)167"),
            "hate": ("(O)168", "(O)170"),
        }),
        gift_reactions=MappingProxyType({
            "love": "Oh—look how the light catches it! I have to paint this tonight, @.$l",
            "like": "This palette is inspiring. Thank you for bringing it by.$h",
            "dislike": "Mmm... I'm not sure I can find a place for this in the studio.",
            "hate": "Oh dear... please don't set that near the wet canvases.$s",
            "neutral": "Thank you, @. That's kind of you.",
        }),
        engagement_dialogue=(
            "I've mapped a hundred constellations, @, and you're still my favorite light.$l",
            "I can't wait to hang our first painted sky on the farmhouse wall.$h",
        ),
    ),
    StarterArchetype(
        id="tinkerer",
        name="Mountain Tinkerer",
        summary="An inventive clockmaker and amateur miner who trades gears at the Blacksmith and explores the Mountain ridge.",
        tagline="Pocket gears, brass springs, and a lantern for the caves.",
        occupation="Clockmaker & Tinkerer",
        bio=(
            "Repairs pocket watches, weather vanes, and stubborn farm sprinklers with equal enthusiasm. "
            "Always carries a spare wrench and a notebook crammed with gear ratios."
        ),
        season="spring",
        day=19,
        manners="neutral",
        social_anxiety="neutral",
        optimism="positive",
        home_map="Mountain",
        home_x=32,
        home_y=26,
        dialogues=(
            ("Introduction", "Hey there! You're @, right? Welcome to the valley!#$b#If a hinge squeaks or a clock stops ticking on your farm, you know who to call.$h"),
            ("Mon", "Started the week by recalibrating my brass compass.#$b#It only points north-ish right now, which I'm calling progress.$h"),
            ("Tue", "Clint showed me how he tempers copper ingots at the forge.#$b#Good metalwork is basically magic with better math."),
            ("Wed", "Every gear in a watch has a tiny job, and none of them work alone.#$b#Kind of like a small town, when you think about it."),
            ("Thu", "Found a neat quartz seam up by the mountain ridge today!$h#$b#Clean crystals make the best little bearings."),
            ("Fri", "My pockets jingle every time I take a step.#$b#Half spare screws, half lucky pebbles—don't judge.$u"),
            ("Sat", "If you're ever heading into the mines, keep your lantern trimmed and your boots laced tight.#$b#And save any strange geodes for me to inspect!$h"),
            ("Sun", "Taking the evening slow at the Saloon with my sketchbook.#$b#Pull up a stool anytime, @—I'd love to hear how the farm's running.$h"),
        ),
        schedule=(
            ("600", "Mountain", 32, 26, "down", "Calibrate pocket watches in the crisp mountain air"),
            ("930", "Blacksmith", 6, 15, "up", "Compare ore samples and borrow Clint's caliper"),
            ("1430", "Mountain", 48, 12, "right", "Scout fresh quartz veins near the mine ridge"),
            ("1900", "Saloon", 16, 20, "left", "Unwind at the Saloon with a notebook full of gear sketches"),
        ),
        gifts=MappingProxyType({
            "love": ("(O)336", "(O)337", "(O)749", "(O)787"),
            "like": ("(O)334", "(O)335", "(O)80", "(O)338"),
            "dislike": ("(O)92", "(O)152"),
            "hate": ("(O)168", "(O)171"),
        }),
        gift_reactions=MappingProxyType({
            "love": "By the gears! Do you know how clean a mechanism I can build with this?!$l",
            "like": "Nice! Good metal and clean stone never go to waste on my workbench.$h",
            "dislike": "Sticky stuff gums up the clockwork... maybe not for me.",
            "hate": "Nope, nope—that goes straight in the scrap bin before it jams a spring.$a",
            "neutral": "Thanks, @. Might find a use for it in the workshop.",
        }),
        engagement_dialogue=(
            "Best thing I've ever built? Nothing compares to the future we're building, @.$l",
            "Already drafted blueprints for a double workbench in the farmhouse!$h",
        ),
    ),
]

STARTERS_BY_ID: Mapping[str, StarterArchetype] = MappingProxyType({starter.id: starter for starter in STARTERS})


def starter_by_id(starter_id: str) -> StarterArchetype:
    """Return a starter archetype by ID or raise ValueError."""
    if not isinstance(starter_id, str) or starter_id not in STARTERS_BY_ID:
        raise ValueError(f"Unknown starter archetype: {starter_id!r}.")
    return STARTERS_BY_ID[starter_id]


def create_starter_project(name: str, *, starter_id: str = "blank", romanceable: bool = True) -> dict:
    """Create a fresh, normalized project document seeded from a starter archetype."""
    starter = starter_by_id(starter_id)
    if type(romanceable) is not bool:
        raise ValueError("romanceable must be true or false.")
    raw_name = name.strip() if isinstance(name, str) else ""
    display_name = raw_name or "New character"
    internal_name = internal_name_for(raw_name) if raw_name else "NewCharacter"
    document = new_project()
    character = document["character"]
    character.update(
        name=display_name,
        internal_name=internal_name,
        romanceable=romanceable,
    )
    if starter.id != "blank":
        character.update(
            tagline=starter.tagline,
            occupation=starter.occupation,
            bio=starter.bio,
            season=starter.season,
            day=starter.day,
            manners=starter.manners,
            social_anxiety=starter.social_anxiety,
            optimism=starter.optimism,
            home_map=starter.home_map,
            home_x=starter.home_x,
            home_y=starter.home_y,
            dialogues=[
                {"id": str(uuid.uuid4()), "trigger": trigger, "text": text}
                for trigger, text in starter.dialogues
            ],
            schedule=[
                {
                    "id": str(uuid.uuid4()),
                    "time": time,
                    "location": location,
                    "x": x,
                    "y": y,
                    "facing": facing,
                    "activity": activity,
                }
                for time, location, x, y, facing, activity in starter.schedule
            ],
            gifts={
                "love": list(starter.gifts["love"]),
                "like": list(starter.gifts["like"]),
                "dislike": list(starter.gifts["dislike"]),
                "hate": list(starter.gifts["hate"]),
                "reactions": dict(starter.gift_reactions),
            },
        )
    if starter.engagement_dialogue:
        character["engagement_dialogue"] = list(starter.engagement_dialogue)
    character["events"] = new_romance_events(character)
    return document
