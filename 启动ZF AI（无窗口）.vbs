' Start ZF AI without a console window (pythonw.exe).
' Double-click this file to launch. Logs: %APPDATA%\NexusAI\logs\nexus.log
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01"
sh.Run """C:\Users\Administrator\AppData\Local\Programs\Python\Python314\pythonw.exe"" ""main.py""", 0, False
