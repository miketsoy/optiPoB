' Launch one item-set optimizer run (no console window, no focus steal).
Option Explicit
Dim shell, fso, root, pythonw, requestPath, cmd
If WScript.Arguments.Count < 1 Then WScript.Quit 2
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
pythonw = root & "\.venv-optimizer-ui\Scripts\pythonw.exe"
If Not fso.FileExists(pythonw) Then WScript.Quit 1
requestPath = WScript.Arguments(0)
shell.CurrentDirectory = root
cmd = """" & pythonw & """ -m optimizer_ui.optimizer_runner --request """ & requestPath & """"
shell.Run cmd, 0, False
