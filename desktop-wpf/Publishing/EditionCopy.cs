using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace Workshop.Desktop;

internal sealed partial class PublishWindow
{
    internal static async Task<bool> SaveCopyAsync(Window owner, CoreHost host, string editionId, string title)
    {
        try
        {
            var dialog = new SaveFileDialog
            {
                Title = "另存唯讀成品 · 請使用新檔名", Filter = "EPUB 電子書|*.epub", DefaultExt = ".epub",
                FileName = SuggestedName(title), CheckPathExists = true, OverwritePrompt = false,
                DereferenceLinks = false, AddToRecent = false
            };
            if (dialog.ShowDialog(owner) != true) return false;
            string target = dialog.FileName;
            var file = await host.CallAsync("GET", $"/editions/{editionId}/file", null, CancellationToken.None);
            await Task.Run(() => WriteCopy(file, host.LibraryRoot, target));
            return true;
        }
        catch (Exception ex)
        {
            string reason = ex is InvalidOperationException or CoreHostException ? ex.Message :
                "未能另存成品。請檢查磁碟空間與權限，再選擇本機的新檔名。";
            MessageBox.Show(owner, reason, "另存 EPUB", MessageBoxButton.OK, MessageBoxImage.Warning);
            return false;
        }
    }

    private static readonly Regex DeviceName = new(
        @"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\.|$)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal static string SuggestedName(string title)
    {
        var invalid = Path.GetInvalidFileNameChars();
        string name = string.Concat(title.Take(100).Where(c => !invalid.Contains(c) && !char.IsControl(c)
            && char.GetUnicodeCategory(c) != System.Globalization.UnicodeCategory.Format)).Trim().Trim('.').Trim();
        if (name.Length > 0 && char.IsHighSurrogate(name[^1])) name = name[..^1];
        if (name.Length == 0 || DeviceName.IsMatch(name)) name = "閱讀成品";
        return name + ".epub";
    }

    // Resolve aliases (short names, junctions and substituted drive letters)
    // through a directory handle. Write via its actual mounted volume path.
    private static SafeFileHandle DirectoryHandle(string path, out string canonical)
    {
        const uint openExisting = 3, backupSemantics = 0x02000000, volumeNameGuid = 1;
        var handle = CreateFileW(path, 0, FileShare.ReadWrite, 0, openExisting, backupSemantics, 0);
        var buffer = new StringBuilder(32768);
        uint length = handle.IsInvalid ? 0 : GetFinalPathNameByHandleW(handle, buffer, (uint)buffer.Capacity, volumeNameGuid);
        if (length == 0 || length >= buffer.Capacity)
        {
            handle.Dispose();
            throw new InvalidOperationException("無法核對本機目錄，請另選位置。");
        }
        canonical = buffer.ToString().TrimEnd('\\') + "\\";
        return handle;
    }

    internal static void WriteCopy(JsonElement file, string library, string path)
    {
        string name = Path.GetFileName(path);
        if (!Path.IsPathFullyQualified(path) || path.StartsWith('\\') || path.StartsWith('/') ||
            path.AsSpan(2).Contains(':') || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
            DeviceName.IsMatch(name) || name.Length <= 5 || !name.EndsWith(".epub", StringComparison.OrdinalIgnoreCase) ||
            new DriveInfo(Path.GetPathRoot(path)!).DriveType is not (DriveType.Fixed or DriveType.Removable))
            throw new InvalidOperationException("請選擇本機資料夾，並使用有效的 .epub 新檔名。");

        string directory = Path.GetDirectoryName(Path.GetFullPath(path))!;
        using var parent = DirectoryHandle(directory, out string actual);
        using var root = DirectoryHandle(library, out string protectedRoot);
        using var origin = DirectoryHandle(file.GetProperty("protected_root").GetString()!, out string fromCore);
        if (!string.Equals(protectedRoot, fromCore, StringComparison.OrdinalIgnoreCase) ||
            actual.StartsWith(protectedRoot, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("請將 EPUB 另存到書庫以外的資料夾。");
        for (DirectoryInfo? dir = new(directory); dir != null; dir = dir.Parent)
            if (File.Exists(Path.Combine(dir.FullName, "library.sqlite")) ||
                File.Exists(Path.Combine(dir.FullName, ".wpf-preview")))
                throw new InvalidOperationException("請將 EPUB 另存到書庫以外的資料夾。");

        string destination = Path.Combine(actual, name);
        if (File.Exists(destination) || Directory.Exists(destination))
            throw new InvalidOperationException("檔案已存在。原書與既有檔案都不會覆寫，請改用新檔名。");
        byte[] data = file.GetProperty("data").GetBytesFromBase64();
        if (!string.Equals(Convert.ToHexString(SHA256.HashData(data)), file.GetProperty("sha256").GetString(),
                           StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("成品校驗失敗，未另存檔案。");

        // The final rename refuses a destination created after the check above.
        string temporary = Path.Combine(actual, Guid.NewGuid().ToString("N") + ".tmp");
        bool created = false;
        try
        {
            using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                created = true;
                stream.Write(data);
                stream.Flush(true);
            }
            File.Move(temporary, destination, overwrite: false);
            created = false;
        }
        finally { if (created) File.Delete(temporary); }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern SafeFileHandle CreateFileW(string path, uint access, FileShare share, nint security,
        uint creation, uint flags, nint template);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern uint GetFinalPathNameByHandleW(SafeFileHandle file, StringBuilder path, uint size, uint flags);
}
