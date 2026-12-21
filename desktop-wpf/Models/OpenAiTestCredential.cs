using System;
using System.Runtime.InteropServices;

namespace Workshop.Desktop;

internal sealed class OpenAiCredentialException(string message) : InvalidOperationException(message);

// Only the user's generic, application-specific entry. Do not enumerate the vault,
// consult the environment, or retain a copy in the model settings.
internal static class OpenAiTestCredential
{
    internal const string Target = "EPUB-Translation/OpenAI";
    internal const string BaseUrl = "https://api.openai.com/v1";
    private const uint Generic = 1;

    internal static bool IsOfficial(string backend, string endpoint, bool localOnly) =>
        backend is "chat" or "responses" && !localOnly && endpoint == BaseUrl;

    // Only the leading fields through CredentialBlob are needed. FILETIME is two DWORDs.
    [StructLayout(LayoutKind.Sequential)]
    private struct CredentialHeader
    {
        public uint Flags, Type;
        public IntPtr TargetName, Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public uint Size;
        public IntPtr Blob;
    }

    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredReadW(string targetName, uint type, uint flags, out IntPtr credential);

    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("advapi32.dll", ExactSpelling = true)]
    private static extern void CredFree(IntPtr credential);

    internal static string Read()
    {
        if (!OperatingSystem.IsWindows())
            throw new OpenAiCredentialException("請在儲存測試金鑰的 Windows 帳戶下執行。");
        if (!CredReadW(Target, Generic, 0, out var handle))
        {
            throw new OpenAiCredentialException(Marshal.GetLastWin32Error() switch
            {
                1168 => "找不到 EPUB-Translation/OpenAI。請確認同一 Windows 帳戶下的「一般認證」名稱。",
                1312 => "目前無法存取 Windows 登入工作階段。請用儲存金鑰的帳戶執行。",
                _ => "無法讀取 Windows 認證管理員，請檢查登入帳戶與認證權限。"
            });
        }
        try
        {
            var entry = Marshal.PtrToStructure<CredentialHeader>(handle);
            if (entry.Type != Generic || entry.Blob == IntPtr.Zero || entry.Size is 0 or > 2560)
                throw InvalidEntry();
            int size = (int)entry.Size;
            try
            {
                // A password entered through Windows Credential Manager is UTF-16LE.
                if ((size & 1) != 0) throw InvalidEntry();
                return Validate(Marshal.PtrToStringUni(entry.Blob, size / 2)!);
            }
            finally { Marshal.Copy(new byte[size], 0, entry.Blob, size); }
        }
        finally { CredFree(handle); }
    }

    internal static string Validate(string value)
    {
        var key = value.TrimEnd('\0').Trim();
        if (!key.StartsWith("sk-", StringComparison.Ordinal) || key.Length <= 3)
            throw InvalidEntry();
        foreach (char c in key)
            if (c < '!' || c > '~') throw InvalidEntry();
        return key;
    }

    private static OpenAiCredentialException InvalidEntry() =>
        new("EPUB-Translation/OpenAI 的密碼格式不符。請在 Windows 認證管理員確認只填入 OpenAI API Key。");
}
