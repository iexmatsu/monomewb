' monomewb daemon autostart (silent, no console window)
' Place a shortcut to this file in the Startup folder, or copy this file there.
' Uses pythonw.exe so no console window appears.

Set sh = CreateObject("WScript.Shell")
log = "C:\Users\houch\WorkBuddy\WorkbuddyKeyboard\daemon.log"
pyw = "C:\Users\houch\.workbuddy\binaries\python\envs\monomewb\Scripts\pythonw.exe"
cmd = """" & pyw & """ -u -m monomewb.daemon >> """ & log & """ 2>&1"
sh.Run cmd, 0, False
