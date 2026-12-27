using System.Data;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.RegularExpressions;
using StardewValley;
using StardewValley.GameData.Characters;
using StardewValley.GameData.Objects;
using StardewValley.ItemTypeDefinitions;
using Gift = StardewValley.Object;

record Patch(Dictionary<string, bool> When, Dictionary<string, string> Entries);
record Fixture(string Name, Dictionary<string, string> Defaults, Dictionary<string, string> Assignments,
    Dictionary<string, string[]> Expected, Dictionary<string, string> Dialogue, Patch[] Patches, string Tastes);

// Stardew 1.6 uses backslashes even on macOS. .NET 8 no longer converts them on Unix.
class GameContent(string path) : LocalizedContentManager(new Microsoft.Xna.Framework.GameServiceContainer(), path)
{
    protected override Stream OpenStream(string name) => base.OpenStream(name.Replace('\\', '/'));
}

static class Program
{
    const BindingFlags All = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance;
    static readonly string[] Tastes = ["love", "like", "dislike", "hate", "neutral"];

    static int Main(string[] args)
    {
        // Only resolve references from the explicitly selected game, without copying its assemblies.
        var game = Environment.GetEnvironmentVariable("GameDirectory");
        AssemblyLoadContext.Default.Resolving += (context, name) =>
        {
            string path = Path.Combine(game, name.Name + ".dll");
            return File.Exists(path) ? context.LoadFromAssemblyPath(path) : null;
        };
        try
        {
            Run(args.Single(), JsonSerializer.Deserialize<Fixture>(File.ReadAllText("fixture.json")));
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            return 1;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)] // Resolve game types after installing the resolver.
    static void Run(string contentPath, Fixture data)
    {
        Console.WriteLine($"Stardew Valley {typeof(Game1).Assembly.GetName().Version}");
        // Avoid starting graphics, Steam or a real save. Supply just the state the game reads.
        typeof(Game1).GetField("game1", All).SetValue(null, RuntimeHelpers.GetUninitializedObject(typeof(Game1)));
        var farmer = (Farmer)RuntimeHelpers.GetUninitializedObject(typeof(Farmer));
        foreach (string key in new[] { "stats", "mailReceived", "netGender", "name", "currentLocationRef" })
        {
            var field = typeof(Farmer).GetField(key, All);
            field.SetValue(farmer, Activator.CreateInstance(field.FieldType));
        }
        typeof(Game1).GetField("_player", All).SetValue(null, farmer);
        farmer.Name = "June";
        Game1.content = new GameContent(contentPath);
        Game1.objectData = Game1.content.Load<Dictionary<string, ObjectData>>("Data/Objects");
        Game1.NPCGiftTastes = Game1.content.Load<Dictionary<string, string>>("Data/NPCGiftTastes");
        ItemRegistry.AddTypeDefinition(new ObjectDataDefinition());
        var npc = new NPC { Name = data.Name, Birthday_Season = "spring", Birthday_Day = 8 };
        Game1.characterData = new Dictionary<string, CharacterData> { [data.Name] = new() { CanReceiveGifts = true } };
        Game1.season = Season.Spring;
        CheckTastes(npc, data);

        var count = 0;
        foreach (var (condition, alternatives) in data.Expected)
        {
            bool birthday = condition.StartsWith("AcceptBirthdayGift_");
            string id = condition switch
            {
                "neutral" => "454", // a neutral fruit without the Acorn-specific line
                "AcceptGift_(O)309" or "AcceptBirthdayGift_Positive" => "309",
                "AcceptGift_(O)StardropTea" => "StardropTea",
                "AcceptBirthdayGift_Negative" => "168",
                _ => data.Assignments[condition]
            };
            Gift gift = ItemRegistry.Create<Gift>("(O)" + id);
            for (int index = 0; index <= alternatives.Length; index++) // include wraparound
            {
                Game1.year = birthday ? index + 1 : 1;
                Game1.dayOfMonth = birthday ? 8 : index * 7 + 2; // avoid birthday for ordinary gifts
                Game1.stats.DaysPlayed = (uint)((Game1.year - 1) * 112 + Game1.dayOfMonth);
                typeof(NPC).GetField("dialogue", All).SetValue(npc, DialogueForYear(data, Game1.year));
                var reaction = (Dialogue)typeof(NPC).GetMethod("GetGiftReaction", All).Invoke(
                    npc, [farmer, gift, npc.getGiftTasteForThisItem(gift)]);
                CheckDialogue(reaction, alternatives[index % alternatives.Length], $"{condition}, day {Game1.stats.DaysPlayed}");
                count++;
            }
        }
        Console.WriteLine($"PASS {count} gift dialogues with wraparound. Content Patcher year bindings were simulated.");
    }

    static void CheckTastes(NPC npc, Fixture data)
    {
        int overrides = 0;
        foreach (var (id, taste) in data.Defaults)
        {
            var item = ItemRegistry.Create<Gift>("(O)" + id);
            Game1.NPCGiftTastes.Remove(data.Name);
            if (npc.getGiftTasteForThisItem(item) != Array.IndexOf(Tastes, taste) * 2)
                throw new Exception($"Unexpected default for {id}, expected {taste}.");
            for (int i = 0; i < Tastes.Length; i++)
            {
                var fields = new string[11];
                fields[2 * i + 1] = id;
                Game1.NPCGiftTastes[data.Name] = string.Join("/", fields);
                if (npc.getGiftTasteForThisItem(item) != 2 * i)
                    throw new Exception($"Override failed for {id}, expected {Tastes[i]}.");
                overrides++;
            }
        }
        if (npc.getGiftTasteForThisItem(ItemRegistry.Create<Gift>("(O)StardropTea")) != 7)
            throw new Exception("Stardrop Tea no longer uses the special gift rule.");
        Game1.NPCGiftTastes[data.Name] = data.Tastes;
        foreach (var (taste, id) in data.Assignments)
        {
            if (npc.getGiftTasteForThisItem(ItemRegistry.Create<Gift>("(O)" + id)) != Array.IndexOf(Tastes, taste) * 2)
                throw new Exception($"Exported taste mismatch for {id}, expected {taste}.");
        }
        Console.WriteLine($"PASS {data.Defaults.Count} ordinary defaults, Stardrop Tea, {overrides} overrides and exported assignments.");
    }

    static Dictionary<string, string> DialogueForYear(Fixture data, int year)
    {
        // Match Content Patcher's QueryValueProvider for the exporter's single Year condition.
        var lines = new Dictionary<string, string>(data.Dialogue);
        using var table = new DataTable();
        foreach (var patch in data.Patches)
        {
            var (key, expected) = patch.When.Single();
            if (!key.StartsWith("Query: ")) throw new Exception($"Unknown condition {key}.");
            string expression = key["Query: ".Length..].Replace("{{Year}}", year.ToString());
            if ((bool)table.Compute(expression, string.Empty) == expected)
                foreach (var (trigger, text) in patch.Entries)
                    lines[trigger] = text;
        }
        return lines;
    }

    static void CheckDialogue(Dialogue reaction, string source, string label)
    {
        var boxes = source.Replace("\n", "#$b#").Split("#$b#");
        reaction.prepareDialogueForDisplay();
        for (int i = 0; i < boxes.Length; i++)
        {
            reaction.prepareCurrentDialogueForDisplay();
            string emotion = Regex.Match(boxes[i], @"\$[hsula]$").Value;
            string expected = boxes[i][..^emotion.Length].Replace("@", "June");
            if (reaction.getCurrentDialogue() != expected)
                throw new Exception($"{label} expected '{expected}', got '{reaction.getCurrentDialogue()}'.");
            if (emotion.Length > 0 && reaction.CurrentEmotion != emotion)
                throw new Exception($"{label} expected {emotion}, got {reaction.CurrentEmotion}.");
            if (reaction.isOnFinalDialogue() != (i == boxes.Length - 1))
                throw new Exception($"{label} wrong number of dialogue boxes.");
            if (i < boxes.Length - 1) reaction.exitCurrentDialogue();
        }
    }
}
