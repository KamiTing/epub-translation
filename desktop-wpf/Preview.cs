using System;
using System.IO;
using System.Reflection;
using System.Text;

namespace Workshop.Desktop;

// The core performs recovery at startup. The preview uses its own isolated library.
// The marker is an accident guard, not an invitation to mark a real library as a copy.
internal sealed record Preview(string Python, string Engine, string Library, bool Sample)
{
    public static readonly string Version = typeof(Preview).Assembly
        .GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;

    public static Preview Resolve(string[] args)
    {
        string root = AppContext.BaseDirectory;
        string engine = Path.Combine(root, "engine");
        string python = File.ReadAllText(Path.Combine(root, "python.path"), Encoding.UTF8).Trim();
        if (!Path.IsPathFullyQualified(python) || !File.Exists(python) ||
            !File.Exists(Path.Combine(engine, "core", "server.py")))
            throw new FileNotFoundException();

        string path = args switch
        {
            [] => Path.Combine(root, "library"),
            ["--sample"] => Path.Combine(root, "sample"),
            ["--library", var copy] when Path.IsPathFullyQualified(copy) => copy,
            _ => throw new InvalidDataException()
        };
        var library = new DirectoryInfo(path);
        if (library.FullName.StartsWith(@"\\", StringComparison.Ordinal) ||
            new DriveInfo(library.Root.FullName).DriveType != DriveType.Fixed)
            throw new InvalidDataException();
        CheckPath(library);
        foreach (FileSystemInfo entry in library.EnumerateFileSystemInfos())
            if ((entry.Attributes & FileAttributes.ReparsePoint) != 0)
                throw new InvalidDataException();
        string marker = Path.Combine(library.FullName, ".wpf-preview");
        if (!File.Exists(marker) || !File.Exists(Path.Combine(library.FullName, "library.sqlite")) ||
            new FileInfo(marker).Length > 64 ||
            File.ReadAllText(marker).Trim() != "wpf-preview-v1")
            throw new InvalidDataException();
        return new Preview(python, engine, library.FullName, args is ["--sample"]);
    }

    private static void CheckPath(DirectoryInfo dir)
    {
        if (dir.Parent != null) CheckPath(dir.Parent);
        if (dir.Name.Equals("data", StringComparison.OrdinalIgnoreCase) ||
            !dir.Exists || (dir.Attributes & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException();
    }
}
