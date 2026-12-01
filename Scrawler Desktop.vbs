Option Explicit
Dim files, shell, root, python, launcher, backend
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = files.GetParentFolderName(WScript.ScriptFullName)
launcher = files.BuildPath(root, "launcher.py")
For Each backend In Array("cpu", "cuda", "rocm", "xpu")
    python = files.BuildPath(root, ".local\scrawler-desktop\" & backend & "\Scripts\pythonw.exe")
    If files.FileExists(python) Then
        shell.CurrentDirectory = root
        shell.Environment("PROCESS")("PYTHONUTF8") = "1"
        shell.Run """" & python & """ """ & launcher & """", 1, False
        WScript.Quit 0
    End If
Next
MsgBox "Run python setup.py from the Scrawler Desktop folder first.", vbExclamation, "Scrawler Desktop"
WScript.Quit 1
