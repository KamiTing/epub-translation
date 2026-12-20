using System;
using System.IO;
using System.Reflection;
using System.Text;

namespace Workshop.Desktop;

// No environment variable or caller-supplied path can select a production
// library. Only the staged installation can use its own sibling data folder.
internal sealed record Preview(string Python, string Engine, string Library, bool Sample, bool Installed = false)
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

        var package = new DirectoryInfo(root);
        string acceptance = Path.Combine(root, "installed.version");
        if (args is ["--installed"] || File.Exists(acceptance))
        {
            if (args is not ([] or ["--installed"]) || !package.Name.Equals("wpf", StringComparison.OrdinalIgnoreCase)
                || package.Parent?.Name != ".runtime" || package.Parent.Parent is not { } home)
                throw new InvalidDataException();
            CheckPath(package);
            var data = new DirectoryInfo(Path.Combine(home.FullName, "data"));
            var database = new FileInfo(Path.Combine(data.FullName, "library.sqlite"));
            var markerFile = new FileInfo(acceptance);
            if (new DriveInfo(home.Root.FullName).DriveType != DriveType.Fixed ||
                !data.Exists || !database.Exists || !markerFile.Exists || markerFile.Length > 64 ||
                ((data.Attributes | database.Attributes | markerFile.Attributes) & FileAttributes.ReparsePoint) != 0 ||
                File.ReadAllText(acceptance).Trim() != Version || File.Exists(Path.Combine(data.FullName, ".wpf-preview")))
                throw new InvalidDataException();
            return new Preview(python, engine, data.FullName, false, true);
        }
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
