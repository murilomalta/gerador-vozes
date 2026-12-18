' Abre o Gerador de Vozes D1 SEM janela preta: o servidor roda escondido (pythonw) e o app abre em janela propria.
' O servidor se desliga sozinho quando a janela do app fecha. Clicar de novo com o app aberto so traz outra janela.
' Python: o do Duck Right Click (instalado pelo Duck Manager em qualquer PC); na pasta de trabalho do Murilo, o venv dele.
' Argumentos (so para testes): --porta=8767 --sem-navegador --timeout=30 --grace=3
Dim sh, fs, pasta, py, args, i, candidatos, c
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
pasta = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
' 24/11/2026 (regra do Murilo: nenhum app depende de outro): primeiro o Python da BASE DO DUCK, que o Duck Manager 0.36+
' instala sozinho junto com o Gerador (%LOCALAPPDATA%\DuckBase); o do Duck Right Click fica de reserva (quem ja tinha).
Dim base, rc, dev
base = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\DuckBase\ambiente\venv-leve\Scripts\pythonw.exe"
' a base so vale COMPLETA (o preparar grava o pronto.json no fim): montada pela metade perde para a do Right Click
If Not fs.FileExists(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\DuckBase\ambiente\pronto.json") Then base = ""
rc = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\DuckRightClick\ambiente\venv-leve\Scripts\pythonw.exe"
dev = sh.ExpandEnvironmentStrings("%USERPROFILE%") & "\.claude\skills\vsl-term-swap\.venv\Scripts\pythonw.exe"
If fs.FileExists(pasta & "..\assets\heygen.py") Then
  candidatos = Array(base, rc, dev)   ' instalado pelo Duck Manager
Else
  candidatos = Array(dev, base, rc)   ' pasta de trabalho do Murilo (o venv dele ja tem o Whisper)
End If
py = ""
For Each c In candidatos
  If py = "" And fs.FileExists(c) Then py = c
Next
If py = "" Then
  MsgBox "Falta preparar a base do Duck neste computador (o Python que o Gerador de Vozes usa)." & vbCrLf & vbCrLf & _
         "Abra o Duck Manager: ele prepara sozinho, uma vez so. Depois abra o Gerador de novo.", vbExclamation, "Gerador de Vozes D1"
  WScript.Quit 1
End If
args = ""
For i = 0 To WScript.Arguments.Count - 1
  args = args & " " & WScript.Arguments(i)
Next
sh.Run """" & py & """ """ & pasta & "app.py"" --sai-ao-fechar" & args, 0, False
