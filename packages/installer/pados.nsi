; SPDX-License-Identifier: AGPL-3.0-only
; The Windows setup program of PADOS: for one account, without administrator rights. build_installer.py runs makensis with
;   STAGE (folder with everything to install), OUT, VERSION, VERSION4 (a.b.c.d), ICON
;
; Silent use:  setup.exe /S [/APPID=name] [/HOME=folder] [/AUTOSTART=yes|no] [/D=folder]      (/D last, without quotes)
;              uninstall.exe /S [/DELETEDATA=yes]
; Exit codes:  0 done, 1 cancelled, 2 refused or failed (the earlier version is still there)

Unicode true
ManifestDPIAware true
RequestExecutionLevel user
!ifdef FAST  ; for tests: a larger file in a fraction of the time
SetCompressor zlib
!else
SetCompressor /SOLID lzma
!endif
SetOverwrite on

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"
!include "x64.nsh"
!include "nsDialogs.nsh"

!define PROGRAM '"$INSTDIR\package\runtime\python\pythonw.exe" -I -B -m pados.install.desktop'
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall"

Name "PADOS"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\PADOS"
BrandingText "PADOS ${VERSION}"
VIProductVersion "${VERSION4}"
VIAddVersionKey "ProductName" "PADOS"
VIAddVersionKey "FileDescription" "PADOS setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "AGPL-3.0-only"

Var AppId
Var DataHome
Var Autostart
Var Checkbox
Var DeleteData
Var Moved

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
Page custom AutostartPage AutostartLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "$(TextRun)"
!define MUI_FINISHPAGE_RUN_FUNCTION StartProgram
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
UninstPage custom un.DataPage un.DataLeave
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "TradChinese"
!include "${TEXTS}"

; ---- values that come from the command line or from install.txt ------------------------------------------------------

; Letters, digits, "-" and "_" only: the value becomes a registry key and a folder name.
!macro CheckAppId
  StrCpy $R1 0
  ${Do}
    StrCpy $R2 $AppId 1 $R1
    ${If} $R2 == ""
      ${ExitDo}
    ${EndIf}
    StrCpy $R3 0
    ${Do}
      StrCpy $R4 "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" 1 $R3
      ${If} $R4 == ""
      ${OrIf} $R4 == $R2
        ${ExitDo}
      ${EndIf}
      IntOp $R3 $R3 + 1
    ${Loop}
    ${If} $R4 == ""
      StrCpy $AppId ""
      ${ExitDo}
    ${EndIf}
    IntOp $R1 $R1 + 1
  ${Loop}
  ${If} $R1 = 0
  ${OrIf} $R1 > 64
    StrCpy $AppId ""
  ${EndIf}
!macroend

; $R0 = name of the value -> $R1 = value or ""
!macro ReadRecord UN
Function ${UN}ReadRecord
  StrLen $R3 "$R0="
  StrCpy $R1 ""
  ClearErrors
  FileOpen $R2 "$INSTDIR\install.txt" r
  ${IfNot} ${Errors}
    ${Do}
      ClearErrors
      FileReadUTF16LE $R2 $R4
      ${If} ${Errors}
        ${ExitDo}
      ${EndIf}
      StrCpy $R5 $R4 $R3
      ${If} $R5 == "$R0="
        StrCpy $R1 $R4 "" $R3
        ${Do}
          StrCpy $R5 $R1 1 -1
          ${If} $R5 == "$\r"
          ${OrIf} $R5 == "$\n"
            StrCpy $R1 $R1 -1
          ${Else}
            ${ExitDo}
          ${EndIf}
        ${Loop}
        ${ExitDo}
      ${EndIf}
    ${Loop}
    FileClose $R2
  ${EndIf}
  ClearErrors
FunctionEnd
!macroend
!insertmacro ReadRecord ""
!insertmacro ReadRecord "un."

!macro Refuse TEXT
  MessageBox MB_OK|MB_ICONSTOP "${TEXT}" /SD IDOK
  SetErrorLevel 2
  Quit
!macroend

Function .onInit
  SetShellVarContext current
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    !insertmacro Refuse "$(TextWindows)"
  ${EndIf}
  ${GetParameters} $R9
  ClearErrors
  ${GetOptions} $R9 "/APPID=" $AppId
  ${If} ${Errors}
    StrCpy $AppId "PADOS"
  ${EndIf}
  !insertmacro CheckAppId
  ${If} $AppId == ""
    !insertmacro Refuse "$(TextAppId)"
  ${EndIf}
  ; An installation that exists is upgraded where it is, with the PADOS_HOME that it has.
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 != ""
  ${AndIf} ${FileExists} "$R0\install.txt"
    StrCpy $INSTDIR $R0
  ${EndIf}
  StrCpy $R0 "home"
  Call ReadRecord
  StrCpy $DataHome $R1
  ClearErrors
  ${GetOptions} $R9 "/HOME=" $R0
  ${IfNot} ${Errors}
    ${If} $DataHome != ""
    ${AndIf} $DataHome != $R0
      !insertmacro Refuse "$(TextOtherHome)"
    ${EndIf}
    StrCpy $DataHome $R0
  ${EndIf}
  StrCpy $Autostart 0
  ${If} ${FileExists} "$SMSTARTUP\$AppId.lnk"
    StrCpy $Autostart 1
  ${EndIf}
  ClearErrors
  ${GetOptions} $R9 "/AUTOSTART=" $R0
  ${IfNot} ${Errors}
    StrCpy $Autostart 0
    ${If} $R0 == "yes"
      StrCpy $Autostart 1
    ${EndIf}
  ${EndIf}
FunctionEnd

Function AutostartPage
  !insertmacro MUI_HEADER_TEXT "$(TextOptions)" "$(TextOptionsMore)"
  nsDialogs::Create 1018
  Pop $R0
  ${NSD_CreateCheckbox} 0 10u 100% 12u "$(TextAutostart)"
  Pop $Checkbox
  ${If} $Autostart = 1
    ${NSD_Check} $Checkbox
  ${EndIf}
  ${NSD_CreateLabel} 0 32u 100% 60u "$(TextData)"
  Pop $R0
  nsDialogs::Show
FunctionEnd

Function AutostartLeave
  ${NSD_GetState} $Checkbox $Autostart
FunctionEnd

Function StartProgram
  Exec '${PROGRAM} open'
FunctionEnd

; ---- install ------------------------------------------------------------------------------------------------------------

; Refuses a folder with files of somebody else: the uninstaller deletes only what the setup made, and so must an upgrade.
; Outside the user's profile another account may have made the folder: it would stay its owner, and programs that it put
; there would run as this user. So there only the registered installation, or a folder that the setup makes itself, will do.
Function CheckFolder
  StrLen $R1 "$PROFILE\"
  StrCpy $R2 "$INSTDIR" $R1
  ${If} $R2 != "$PROFILE\"
    ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
    ${If} $R0 != $INSTDIR
    ${AndIf} ${FileExists} "$INSTDIR"
      !insertmacro Refuse "$(TextNewFolder)"
    ${EndIf}
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\install.txt"
    Return
  ${EndIf}
  ${DirState} "$INSTDIR" $R0
  ${If} $R0 = 1
    !insertmacro Refuse "$(TextFolder)"
  ${EndIf}
FunctionEnd

Function StopRunning
  ${IfNot} ${FileExists} "$INSTDIR\package\runtime\python\pythonw.exe"
    Return
  ${EndIf}
  ${Do}
    DetailPrint "$(TextStopping)"
    ClearErrors
    ExecWait '${PROGRAM} stop --quiet' $R0
    ${If} ${Errors}
      StrCpy $R0 1
    ${EndIf}
    ${If} $R0 = 0
      Return
    ${EndIf}
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(TextNotStopped)" /SD IDCANCEL IDRETRY again
    SetErrorLevel 2
    Quit
    again:
  ${Loop}
FunctionEnd

; Below the user's profile Windows keeps other accounts out. Elsewhere (C:\Tools, another drive) a new folder can usually be
; changed by every account of the computer, which could then exchange programs that this user runs.
Function ProtectFolder
  StrLen $R1 "$PROFILE\"
  StrCpy $R2 "$INSTDIR" $R1
  ${If} $R2 == "$PROFILE\"
    Return
  ${EndIf}
  ReadEnvStr $R3 USERDOMAIN
  ReadEnvStr $R4 USERNAME
  nsExec::ExecToLog '"$SYSDIR\icacls.exe" "$INSTDIR" /inheritance:r /grant:r "$R3\$R4:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"'
  Pop $R0
  ${If} $R0 != "0"
    !insertmacro Refuse "$(TextNotProtected)"
  ${EndIf}
FunctionEnd

!macro MoveAside NAME
  ${If} $Moved != "failed"
    RMDir /r "$INSTDIR\${NAME}.old"
    ${If} ${FileExists} "$INSTDIR\${NAME}\*.*"
      ClearErrors
      Rename "$INSTDIR\${NAME}" "$INSTDIR\${NAME}.old"
      ${If} ${Errors}
        StrCpy $Moved "failed"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro MoveBack NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}.old\*.*"
    RMDir /r "$INSTDIR\${NAME}"
    Rename "$INSTDIR\${NAME}.old" "$INSTDIR\${NAME}"
  ${EndIf}
!macroend

Function MoveAllBack
  !insertmacro MoveBack "node"
  !insertmacro MoveBack "cli"
  !insertmacro MoveBack "package"
  !insertmacro MoveBack "postgres"
FunctionEnd

Function WriteRecord
  FileOpen $R2 "$INSTDIR\install.txt" w
  FileWriteUTF16LE /BOM $R2 "version=${VERSION}$\r$\n"
  FileWriteUTF16LE $R2 "appid=$AppId$\r$\n"
  ${If} $DataHome != ""
    FileWriteUTF16LE $R2 "home=$DataHome$\r$\n"
  ${EndIf}
  FileClose $R2
FunctionEnd

Function WriteShortcuts
  StrCpy $R6 "$INSTDIR\package\runtime\python\pythonw.exe"
  StrCpy $R7 "-I -B -m pados.install.desktop"
  CreateDirectory "$SMPROGRAMS\$AppId"
  SetOutPath "$INSTDIR"  ; the working directory of the shortcuts
  CreateShortcut "$SMPROGRAMS\$AppId\PADOS.lnk" "$R6" "$R7 open" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextStatus).lnk" "$R6" "$R7 status" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextStop).lnk" "$R6" "$R7 stop" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextTerminal).lnk" "$INSTDIR\PADOS Terminal.cmd" "" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextUninstall).lnk" "$INSTDIR\uninstall.exe"
  Delete "$SMSTARTUP\$AppId.lnk"
  ${If} $Autostart = 1
    CreateShortcut "$SMSTARTUP\$AppId.lnk" "$R6" "$R7 start --quiet" "$INSTDIR\pados.ico"
  ${EndIf}
FunctionEnd

Function WriteUninstallEntry
  StrCpy $R6 "${UNINSTALL_KEY}\$AppId"
  WriteRegStr HKCU $R6 "DisplayName" "$AppId"
  WriteRegStr HKCU $R6 "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU $R6 "DisplayIcon" "$INSTDIR\pados.ico"
  WriteRegStr HKCU $R6 "Publisher" "PADOS"
  WriteRegStr HKCU $R6 "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU $R6 "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU $R6 "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU $R6 "NoModify" 1
  WriteRegDWORD HKCU $R6 "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $R0 $R1 $R2
  IntFmt $R0 "0x%08X" $R0
  WriteRegDWORD HKCU $R6 "EstimatedSize" "$R0"
FunctionEnd

Section "PADOS"
  Call CheckFolder
  Call StopRunning
  CreateDirectory "$INSTDIR"
  Call ProtectFolder
  StrCpy $Moved ""
  !insertmacro MoveAside "node"
  !insertmacro MoveAside "cli"
  !insertmacro MoveAside "package"
  !insertmacro MoveAside "postgres"
  ${If} $Moved == "failed"
    Call MoveAllBack
    !insertmacro Refuse "$(TextInUse)"
  ${EndIf}
  SetOutPath "$INSTDIR"
  ClearErrors
  File /r "${STAGE}\*.*"
  ${If} ${Errors}
    Call MoveAllBack
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
  ClearErrors
  WriteUninstaller "$INSTDIR\uninstall.exe"
  Call WriteRecord
  ${If} ${Errors}
    Call MoveAllBack
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
  RMDir /r "$INSTDIR\node.old"
  RMDir /r "$INSTDIR\cli.old"
  RMDir /r "$INSTDIR\package.old"
  RMDir /r "$INSTDIR\postgres.old"
  Call WriteShortcuts
  Call WriteUninstallEntry
  SetErrorLevel 0
SectionEnd

; ---- uninstall ----------------------------------------------------------------------------------------------------------

Function un.onInit
  SetShellVarContext current
  StrCpy $R0 "appid"
  Call un.ReadRecord
  StrCpy $AppId $R1
  !insertmacro CheckAppId
  ${If} $AppId == ""
    !insertmacro Refuse "$(TextNoRecord)"
  ${EndIf}
  StrCpy $DeleteData 0
  ${GetParameters} $R9
  ClearErrors
  ${GetOptions} $R9 "/DELETEDATA=" $R0
  ${IfNot} ${Errors}
  ${AndIf} $R0 == "yes"
    StrCpy $DeleteData 1
  ${EndIf}
FunctionEnd

Function un.DataPage
  !insertmacro MUI_HEADER_TEXT "$(TextKeep)" "$(TextKeepMore)"
  nsDialogs::Create 1018
  Pop $R0
  ${NSD_CreateLabel} 0 0 100% 50u "$(TextKept)"
  Pop $R0
  ${NSD_CreateCheckbox} 0 60u 100% 12u "$(TextDelete)"
  Pop $Checkbox
  nsDialogs::Show
FunctionEnd

Function un.DataLeave
  ${NSD_GetState} $Checkbox $DeleteData
  ${If} $DeleteData = 1
    MessageBox MB_YESNO|MB_ICONEXCLAMATION|MB_DEFBUTTON2 "$(TextDeleteSure)" IDYES sure
    ${NSD_Uncheck} $Checkbox
    StrCpy $DeleteData 0
    Abort
    sure:
  ${EndIf}
FunctionEnd

Section "Uninstall"
  DetailPrint "$(TextStopping)"
  ClearErrors
  ${If} $DeleteData = 1
    ExecWait '${PROGRAM} delete-data --yes --quiet' $R0
  ${Else}
    ExecWait '${PROGRAM} stop --quiet' $R0
  ${EndIf}
  ${If} ${Errors}
    StrCpy $R0 1
  ${EndIf}
  ${If} $R0 <> 0
    !insertmacro Refuse "$(TextNotRemoved)"
  ${EndIf}
  ; Only the folders and files that the setup makes; anything else in the folder stays.
  RMDir /r "$INSTDIR\node"
  RMDir /r "$INSTDIR\cli"
  RMDir /r "$INSTDIR\package"
  RMDir /r "$INSTDIR\postgres"
  !include "${FILES}"
  Delete "$INSTDIR\install.txt"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  RMDir /r "$SMPROGRAMS\$AppId"
  Delete "$SMSTARTUP\$AppId.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}\$AppId"
  SetErrorLevel 0
SectionEnd
