Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "D:\harness\study-inbox"
sh.Run "cmd.exe /c ""start.cmd""", 0, False
