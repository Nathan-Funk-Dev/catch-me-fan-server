// Patches a player's own copy of Catch Me to use a revival server.
//
//   CatchMeRevivalPatcher.exe [game dir] [host:port]
//   CatchMeRevivalPatcher.exe [game dir] --restore
//
// With no address argument it reads server.txt next to the exe, then asks.
// The game folder is found automatically in the usual Steam locations.
//
// Always works from Assembly-CSharp.dll.orig (made on first run), so it can be
// re-run with a different address. Changes:
//   1. Both server addresses in Globals are replaced.
//   2. CanvasForLogin.TryLogin is replaced by CatchMeRevival.RevivalLogin.TryLogin:
//      no Steam Web API, a per-player key, and a prompt for servers that use access codes.
//   3. CanvasForMagician's movie calls tolerate the missing intro movie.
//   4. CatchMeRevival.dll is written next to Assembly-CSharp.dll.
using System;
using System.IO;
using System.Linq;
using System.Reflection;

static class Program
{
    const string DefaultGameDir = @"C:\Program Files (x86)\Steam\steamapps\common\Catch Me";
    static readonly string[] OriginalServers = { "catchme-server-china.com:42788", "catchme-server-global.com:42788" };

    static int Main(string[] args)
    {
        AppDomain.CurrentDomain.AssemblyResolve += (s, e) =>
            new AssemblyName(e.Name).Name == "Mono.Cecil" ? Assembly.Load(Resource("Mono.Cecil.dll")) : null;
        try { return Run(args); }
        catch (Exception e) { Console.Error.WriteLine("error: " + e.Message); Pause(); return 1; }
    }

    static int Run(string[] args)
    {
        bool restore = args.Contains("--restore");
        var rest = args.Where(a => a != "--restore").ToList();
        string gameDir = rest.FirstOrDefault(a => Directory.Exists(a)) ?? FindGame();
        string address = rest.FirstOrDefault(a => !Directory.Exists(a));
        if (gameDir == null)
            throw new Exception("game folder not found; pass it as the first argument");
        string managed = Path.Combine(gameDir, "CatchMe_Data", "Managed");
        string dll = Path.Combine(managed, "Assembly-CSharp.dll");
        string orig = dll + ".orig";
        string helper = Path.Combine(managed, "CatchMeRevival.dll");
        if (!File.Exists(dll) && !File.Exists(orig))
            throw new Exception("no Assembly-CSharp.dll in " + managed);

        if (restore)
        {
            if (!File.Exists(orig)) throw new Exception("no backup at " + orig);
            File.Copy(orig, dll, true);
            if (File.Exists(helper)) File.Delete(helper);
            Console.WriteLine("Restored the original game files.");
            Pause();
            return 0;
        }
        string serverTxt = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "server.txt");
        if (string.IsNullOrEmpty(address) && File.Exists(serverTxt))
            address = File.ReadAllText(serverTxt).Trim();
        if (string.IsNullOrEmpty(address))
        {
            Console.Write("Server address (host:port): ");
            address = (Console.ReadLine() ?? "").Trim();
        }
        if (address.Length == 0 || address.Contains("/") || !address.Contains(":"))
            throw new Exception("address must look like host:port, e.g. play.example.com:42788");
        if (!File.Exists(orig))
        {
            File.Copy(dll, orig);
            Console.WriteLine("Backup: " + orig);
        }
        File.WriteAllBytes(helper, Resource("CatchMeRevival.dll"));
        Patch.Apply(orig, dll, managed, address, OriginalServers);
        Console.WriteLine("Patched. The game now connects to " + address + ".");
        Pause();
        return 0;
    }

    static string FindGame()
    {
        var candidates = new[] { Directory.GetCurrentDirectory(), AppDomain.CurrentDomain.BaseDirectory, DefaultGameDir }
            .Concat("CDEFGHIJ".Select(d => d + @":\SteamLibrary\steamapps\common\Catch Me"));
        return candidates.FirstOrDefault(d => File.Exists(Path.Combine(d, "CatchMe_Data", "Managed", "Assembly-CSharp.dll")));
    }

    internal static byte[] Resource(string name)
    {
        using (var s = typeof(Program).Assembly.GetManifestResourceStream(name))
        using (var m = new MemoryStream()) { s.CopyTo(m); return m.ToArray(); }
    }

    static void Pause()
    {
        if (!Console.IsInputRedirected && Environment.GetCommandLineArgs().Length <= 2)   // double-clicked, or a folder dropped on it
        {
            Console.WriteLine("Press Enter to close.");
            Console.ReadLine();
        }
    }
}
