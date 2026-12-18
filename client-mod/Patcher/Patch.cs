using System;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

// Kept apart from Program so Mono.Cecil is only loaded after AssemblyResolve is hooked.
static class Patch
{
    public static void Apply(string source, string target, string managedDir, string address, string[] servers)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(managedDir);
        byte[] bytes = File.ReadAllBytes(source);   // read fully so the target can be overwritten
        using (var asm = AssemblyDefinition.ReadAssembly(new MemoryStream(bytes),
                   new ReaderParameters { AssemblyResolver = resolver }))
        using (var helper = AssemblyDefinition.ReadAssembly(Path.Combine(managedDir, "CatchMeRevival.dll"),
                   new ReaderParameters { AssemblyResolver = resolver }))
        {
            var module = asm.MainModule;

            int replaced = 0;
            foreach (var type in module.GetTypes())
                foreach (var m in type.Methods.Where(m => m.HasBody))
                    foreach (var ins in m.Body.Instructions)
                        if (ins.OpCode == OpCodes.Ldstr && servers.Contains((string)ins.Operand))
                        {
                            ins.Operand = address;
                            replaced++;
                        }
            if (replaced != servers.Length)
                throw new Exception("expected " + servers.Length + " server strings, found " + replaced);

            var tryLogin = module.GetType("CanvasForLogin").Methods.Single(m => m.Name == "TryLogin" && !m.HasParameters);
            var replacement = helper.MainModule.GetType("CatchMeRevival.RevivalLogin").Methods.Single(m => m.Name == "TryLogin");
            var body = tryLogin.Body;
            body.Instructions.Clear();
            body.ExceptionHandlers.Clear();
            body.Variables.Clear();
            var il = body.GetILProcessor();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Call, module.ImportReference(replacement));
            il.Emit(OpCodes.Ret);

            var guard = helper.MainModule.GetType("CatchMeRevival.MovieGuard");
            int guarded = 0;
            foreach (var m in module.GetType("CanvasForMagician").Methods.Where(m => m.HasBody))
                foreach (var ins in m.Body.Instructions)
                {
                    var called = ins.Operand as MethodReference;
                    if (called == null || called.DeclaringType.Name != "MovieTexture") continue;
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = module.ImportReference(guard.Methods.Single(g => g.Name == called.Name));
                    guarded++;
                }
            if (guarded != 5)
                throw new Exception("expected 5 movie calls, found " + guarded);

            asm.Write(target);
        }
    }
}
