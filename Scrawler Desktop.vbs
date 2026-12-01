Option Explicit
Dim files, shell, root, python, app
Set files = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = files.GetParentFolderName(WScript.ScriptFullName)
python = files.BuildPath(root, ".local\scrawler-desktop\rocm\Scripts\pythonw.exe")
app = files.BuildPath(root, "app.py")
If Not files.FileExists(python) Then
    MsgBox "Run python setup.py from the Scrawler Desktop folder first.", vbExclamation, "Scrawler Desktop"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
shell.Environment("PROCESS")("PYTHONUTF8") = "1"
shell.Run """" & python & """ """ & app & """", 1, False
