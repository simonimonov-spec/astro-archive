# Shortcuts of Astro Archive with its logo: next to "Astro Archive Beta 2.cmd" (a .cmd file cannot
# have an icon of its own), on the desktop and in the Start menu. They start the program directly
# (no console window) and carry its Windows id (AppUserModelID, the APP_ID of start.pyw), so the
# taskbar groups the running window with them and a pinned button keeps the logo.
# Run by "Astro Archive Beta 2.cmd" at every start; it changes something only when a shortcut is
# missing or not ours yet. A shortcut of another installation (another folder) is left alone.
param([Parameter(Mandatory)][string]$Root, [string[]]$Folders)
$ErrorActionPreference = 'Stop'
$AppId = 'AstroArchive.Beta2'  # the same as APP_ID in start.pyw
$Root = (Resolve-Path -LiteralPath $Root).Path.TrimEnd('\')
$icon = Join-Path $Root 'Interface\assets\logo.ico'
$python = Join-Path $Root '.runtime\python\pythonw.exe'
$arguments = '"' + (Join-Path $Root 'start.pyw') + '"'
$launcher = Join-Path $Root 'Astro Archive Beta 2.cmd'
$description = "Astro Archive Beta 2 ($AppId)"
if (-not (Test-Path -LiteralPath $icon -PathType Leaf) -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { exit }
if (-not $Folders) {
    $Folders = @($Root, [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) | Where-Object { $_ }
}
$shell = New-Object -ComObject WScript.Shell
$todo = @()
foreach ($folder in $Folders) {
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) { continue }
    $path = Join-Path $folder 'Astro Archive Beta 2.lnk'
    if (Test-Path -LiteralPath $path) {
        $link = $shell.CreateShortcut($path)
        $ours = $link.TargetPath -in @($python, $launcher)
        if (-not $ours) { continue }  # another installation's shortcut
        if ($link.TargetPath -eq $python -and $link.Arguments -eq $arguments -and $link.IconLocation -eq "$icon,0" -and
            $link.WorkingDirectory -eq $Root -and $link.Description -eq $description) { continue }  # already done
    }
    $todo += $path
}
if (-not $todo) { exit }

# WScript.Shell cannot set the AppUserModelID: IShellLink and its property store can.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
class AstroShellLink {}

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
interface IAstroShellLinkW {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, IntPtr data, uint flags);
    void GetIDList(out IntPtr list);
    void SetIDList(IntPtr list);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int size);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int size);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int size);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
    void GetHotkey(out short key);
    void SetHotkey(short key);
    void GetShowCmd(out int show);
    void SetShowCmd(int show);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int size, out int index);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
    void Resolve(IntPtr window, uint flags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
struct AstroPropertyKey { public Guid Format; public uint Id; }

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
interface IAstroPropertyStore {
    void GetCount(out uint count);
    void GetAt(uint index, out AstroPropertyKey key);
    void GetValue(ref AstroPropertyKey key, IntPtr value);
    void SetValue(ref AstroPropertyKey key, IntPtr value);
    void Commit();
}

public static class AstroShortcut {
    public static void Save(string path, string target, string arguments, string folder, string icon, string description, string appId) {
        var link = (IAstroShellLinkW)new AstroShellLink();
        link.SetPath(target);
        link.SetArguments(arguments);
        link.SetWorkingDirectory(folder);
        link.SetIconLocation(icon, 0);
        link.SetDescription(description);
        link.SetShowCmd(1);
        // System.AppUserModel.ID as a PROPVARIANT: vt = VT_LPWSTR (31), the text 8 bytes in.
        var key = new AstroPropertyKey { Format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = 5 };
        IntPtr value = Marshal.AllocCoTaskMem(24), text = Marshal.StringToCoTaskMemUni(appId);
        try {
            for (int i = 0; i < 24; i++) Marshal.WriteByte(value, i, 0);
            Marshal.WriteInt16(value, 0, 31);
            Marshal.WriteIntPtr(value, 8, text);
            var store = (IAstroPropertyStore)link;
            store.SetValue(ref key, value);
            store.Commit();
        } finally {
            Marshal.FreeCoTaskMem(text);
            Marshal.FreeCoTaskMem(value);
        }
        ((IPersistFile)link).Save(path, true);
    }
}
'@
foreach ($path in $todo) {
    try { [AstroShortcut]::Save($path, $python, $arguments, $Root, $icon, $description, $AppId) } catch { }
}
