' powershell.exe -WindowStyle Hidden still flashes a console: Windows draws the window before PowerShell can hide it. Run style 0 never creates it.
Set shell = CreateObject("WScript.Shell")
WScript.Quit shell.Run("powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & WScript.Arguments(0) & """", 0, True)
