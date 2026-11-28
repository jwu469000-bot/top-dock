Option Explicit

Dim shell, fileSystem, projectDir, venvPython, interpreter
Set shell = CreateObject("WScript.Shell")
Set fileSystem = CreateObject("Scripting.FileSystemObject")

projectDir = fileSystem.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = projectDir
venvPython = fileSystem.BuildPath(projectDir, ".venv\Scripts\pythonw.exe")

If fileSystem.FileExists(venvPython) Then
    interpreter = Chr(34) & venvPython & Chr(34)
Else
    interpreter = "pythonw.exe"
End If

shell.Run interpreter & " ""main.py""", 0, False
