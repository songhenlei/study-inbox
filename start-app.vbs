Option Explicit
' Study Inbox desktop launcher.
' Run the app through a hidden cmd.exe (Windows-signed host) so CreateProcess,
' not Explorer/ShellExecute, starts the exe: avoids the SmartScreen / "Open File
' - Security Warning" publisher prompts for this locally built unsigned app.
Dim sh, fso, root, exePath
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
exePath = root & "\rust-core\bin\study-inbox-app.exe"
If Not fso.FileExists(exePath) Then
    MsgBox "Study Inbox launcher cannot find:" & vbCrLf & exePath, 16, "Study Inbox"
    WScript.Quit 1
End If
sh.Run "cmd.exe /d /c """ & exePath & """", 0, False
