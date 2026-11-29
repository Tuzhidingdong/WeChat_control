Option Explicit
Dim shell, exitCode, arg, targetBat
Set shell = CreateObject("WScript.Shell")

If WScript.Arguments.Count = 0 Then
    targetBat = "E:\Agent\WeChat\Run_WeChat_Drafts.bat"
Else
    arg = LCase(Trim(WScript.Arguments(0)))
    If arg = "guoke_lowcarbon" Then
        targetBat = "E:\Agent\WeChat\Run_WeChat_Drafts_Guoke.bat"
    ElseIf arg = "research_subscription" Then
        targetBat = "E:\Agent\WeChat\Run_WeChat_Drafts_Research.bat"
    ElseIf arg = "all" Then
        targetBat = "E:\Agent\WeChat\Run_WeChat_Drafts.bat"
    Else
        WScript.Quit 2
    End If
End If

exitCode = shell.Run("cmd.exe /c """ & targetBat & """ --scheduled", 0, True)
WScript.Quit exitCode
