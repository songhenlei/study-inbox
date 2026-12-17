Option Explicit
' Study Inbox desktop launcher.
' Run the app through a hidden cmd.exe (Windows-signed host) so CreateProcess,
' not Explorer/ShellExecute, starts the exe: avoids the SmartScreen / "Open File
' - Security Warning" publisher prompts for this locally built unsigned app.
Dim sh, fso, root, exePath, cmd, i, arg
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
exePath = root & "\rust-core\bin\study-inbox-app.exe"
If Not fso.FileExists(exePath) Then
    MsgBox "Study Inbox launcher cannot find:" & vbCrLf & exePath, 16, "Study Inbox"
    WScript.Quit 1
End If
' No extra arguments: keep the exact command a double-click has always used.
' With arguments (for example --port), quote for cmd /c so the exe and its
' flags stay one command. Callers such as the desktop shortcut pass none.
If WScript.Arguments.Count = 0 Then
    sh.Run "cmd.exe /d /c """ & exePath & """", 0, False
Else
    cmd = "cmd.exe /d /c """"" & exePath & """"
    For i = 0 To WScript.Arguments.Count - 1
        arg = WScript.Arguments(i)
        If InStr(arg, " ") > 0 Or InStr(arg, """") > 0 Then
            cmd = cmd & " """ & Replace(arg, """", """""") & """"
        Else
            cmd = cmd & " " & arg
        End If
    Next
    cmd = cmd & """"
    sh.Run cmd, 0, False
End If
