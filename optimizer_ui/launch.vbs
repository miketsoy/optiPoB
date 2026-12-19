' Launch the optimizer UI with pythonw (no console window, no focus steal).
Option Explicit
Dim shell, fso, root, pythonw, cmd, i
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
pythonw = root & "\.venv-optimizer-ui\Scripts\pythonw.exe"
If Not fso.FileExists(pythonw) Then
  WScript.Echo "pythonw.exe not found: " & pythonw
  WScript.Quit 1
End If
shell.CurrentDirectory = root
cmd = """" & pythonw & """ -m optimizer_ui --keep-pob-focused"
For i = 0 To WScript.Arguments.Count - 1
  cmd = cmd & " " & WScript.Arguments(i)
Next
shell.Run cmd, 0, False
