Set objShell = CreateObject("WScript.Shell")
Set objFSO = CreateObject("Scripting.FileSystemObject")

' Python'u bulmak için fonksiyon
Function FindPython()
    Dim strOutput, strLine, arrLines
    Dim strPythonPaths, strPath, objFolder, objSubFolder, objFile
    Dim strLocalAppData, strProgramFiles, strProgramFilesX86
    Dim intTimeout, intCounter
    
    On Error Resume Next
    
    ' Önce where komutunu dene (PATH'te varsa) - Timeout ile
    Set objExec = objShell.Exec("cmd /c where pythonw 2>nul")
    intTimeout = 50  ' Maksimum 0.5 saniye bekle (50 * 10ms)
    intCounter = 0
    Do While objExec.Status = 0 And intCounter < intTimeout
        WScript.Sleep 10
        intCounter = intCounter + 1
    Loop
    If objExec.Status = 0 Then
        objExec.Terminate
    End If
    strOutput = objExec.StdOut.ReadAll
    If strOutput <> "" Then
        arrLines = Split(strOutput, vbCrLf)
        For Each strLine In arrLines
            strLine = Trim(strLine)
            If strLine <> "" And objFSO.FileExists(strLine) Then
                FindPython = strLine
                Exit Function
            End If
        Next
    End If
    
    ' python'u dene (pythonw yoksa) - Timeout ile
    Set objExec = objShell.Exec("cmd /c where python 2>nul")
    intTimeout = 50  ' Maksimum 0.5 saniye bekle
    intCounter = 0
    Do While objExec.Status = 0 And intCounter < intTimeout
        WScript.Sleep 10
        intCounter = intCounter + 1
    Loop
    If objExec.Status = 0 Then
        objExec.Terminate
    End If
    strOutput = objExec.StdOut.ReadAll
    If strOutput <> "" Then
        arrLines = Split(strOutput, vbCrLf)
        For Each strLine In arrLines
            strLine = Trim(strLine)
            If strLine <> "" And objFSO.FileExists(strLine) Then
                FindPython = strLine
                Exit Function
            End If
        Next
    End If
    
    ' Yaygın Python yollarını kontrol et
    strLocalAppData = objShell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
    strProgramFiles = objShell.ExpandEnvironmentStrings("%ProgramFiles%")
    strProgramFilesX86 = objShell.ExpandEnvironmentStrings("%ProgramFiles(x86)%")
    
    ' %LOCALAPPDATA%\Programs\Python altında ara
    If objFSO.FolderExists(strLocalAppData & "\Programs\Python") Then
        Set objFolder = objFSO.GetFolder(strLocalAppData & "\Programs\Python")
        For Each objSubFolder In objFolder.SubFolders
            If objFSO.FileExists(objSubFolder.Path & "\pythonw.exe") Then
                FindPython = objSubFolder.Path & "\pythonw.exe"
                Exit Function
            ElseIf objFSO.FileExists(objSubFolder.Path & "\python.exe") Then
                FindPython = objSubFolder.Path & "\python.exe"
                Exit Function
            End If
        Next
    End If
    
    ' %ProgramFiles%\Python altında ara
    If objFSO.FolderExists(strProgramFiles & "\Python") Then
        Set objFolder = objFSO.GetFolder(strProgramFiles & "\Python")
        For Each objSubFolder In objFolder.SubFolders
            If objFSO.FileExists(objSubFolder.Path & "\pythonw.exe") Then
                FindPython = objSubFolder.Path & "\pythonw.exe"
                Exit Function
            ElseIf objFSO.FileExists(objSubFolder.Path & "\python.exe") Then
                FindPython = objSubFolder.Path & "\python.exe"
                Exit Function
            End If
        Next
    End If
    
    ' C:\Python altında ara
    If objFSO.FolderExists("C:\Python") Then
        Set objFolder = objFSO.GetFolder("C:\Python")
        For Each objSubFolder In objFolder.SubFolders
            If objFSO.FileExists(objSubFolder.Path & "\pythonw.exe") Then
                FindPython = objSubFolder.Path & "\pythonw.exe"
                Exit Function
            ElseIf objFSO.FileExists(objSubFolder.Path & "\python.exe") Then
                FindPython = objSubFolder.Path & "\python.exe"
                Exit Function
            End If
        Next
    End If
    
    FindPython = ""
    On Error GoTo 0
End Function

' Python script'ini güvenli şekilde çalıştır (uyku modunda çalışabilir)
Function RunPythonScript(strPythonExe, strScript)
    Dim intReturnCode, objExec, intTimeout, intCounter
    On Error Resume Next
    
    ' Exec kullanarak process'i başlat (daha güvenilir)
    Set objExec = objShell.Exec("""" & strPythonExe & """ """ & strScript & """")
    
    ' Process'in bitmesini bekle (maksimum 2 saat = 7200000ms)
    intTimeout = 7200000
    intCounter = 0
    Do While objExec.Status = 0 And intCounter < intTimeout
        WScript.Sleep 100  ' 100ms bekle
        intCounter = intCounter + 100
    Loop
    
    ' Process hala çalışıyorsa sonlandır
    If objExec.Status = 0 Then
        objExec.Terminate
        RunPythonScript = -1  ' Timeout hatası
    Else
        ' Process bitti, çıkış kodunu al
        intReturnCode = objExec.ExitCode
        RunPythonScript = intReturnCode
    End If
    
    If Err.Number <> 0 Then
        RunPythonScript = -1
        Err.Clear
    End If
    On Error GoTo 0
End Function

' Mevcut script'in bulunduğu klasörü al
strScriptPath = objFSO.GetParentFolderName(WScript.ScriptFullName)

' Çalışma dizinini ayarla
objShell.CurrentDirectory = strScriptPath

' Python'un tam yolunu bul
strPythonExe = FindPython()
If strPythonExe = "" Then
    WScript.Echo "HATA: Python bulunamadı! Lütfen Python'un PATH'te olduğundan veya tam yolun ayarlandığından emin olun."
    WScript.Quit 1
End If

' Depolar script'ini çalıştır
strScript = strScriptPath & "\sync_warehouses.py"
intReturnCode = RunPythonScript(strPythonExe, strScript)

' Hata kontrolü - ilk script başarısız olursa çık
If intReturnCode <> 0 Then
    WScript.Quit intReturnCode
End If

' Depolar dağıtım script'ini çalıştır
strScript = strScriptPath & "\sync_warehouses_distribution.py"
intReturnCode = RunPythonScript(strPythonExe, strScript)

' Ürünler script'ini çalıştır
strScript = strScriptPath & "\sync_products.py"
intReturnCode = RunPythonScript(strPythonExe, strScript)

' Çıkış kodunu görev zamanlayıcıya ilet
WScript.Quit intReturnCode