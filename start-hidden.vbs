Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "<repo>"
sh.Run "cmd.exe /c ""start.cmd""", 0, False
