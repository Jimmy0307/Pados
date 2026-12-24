; SPDX-License-Identifier: AGPL-3.0-only
; The Windows setup program of PADOS: for one account, without administrator rights. build_installer.py runs makensis with
;   STAGE (folder with everything to install), OUT, VERSION, VERSION4 (a.b.c.d), ICON,
;   TEXTS, FILES (macro EachFile: the files beside the four folders), GUARD (guard.ps1), LAUNCHER (PADOS.exe), BUILD (names this
;   very content), PROGRAM_MAX and HOME_MAX (longest path of the program folder and of the data folder)
;
; Silent use:  setup.exe /S [/APPID=name] [/HOME=folder] [/AUTOSTART=yes|no] [/D=folder]      (/D last, without quotes)
;              uninstall.exe /S [/DELETEDATA=yes]
; Exit codes:  0 done, 1 cancelled, 2 refused or failed (the earlier version is still there),
;              3 (uninstall) the program is gone, and the data was kept although its deletion was asked for
;
; The new version is copied to a folder of its own (new-BUILD) and every file of it is compared with pados-files.txt. Only then
; the folders change places. setup.pending exists from the first change until the last: what a killed setup left is then undone
; by the next one (FinishInterrupted), before anything else is moved. Mixed or half-copied files never start, because every
; start compares the files with the list (launcher/launcher.c). setup.lock is held open, so that a second setup is refused.
;
; ExecWait is only for the launcher that this setup brings: it cannot be damaged, has a limit for every step and lets no window
; of Windows appear. (Exec and ExecWait start programs with CREATE_DEFAULT_ERROR_MODE, so SetErrorMode here does not reach them.)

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

!define LAUNCH '"$PLUGINSDIR\PADOS.exe" --root "$INSTDIR" --report "$PLUGINSDIR\report.txt"'
!define NEW "$INSTDIR\new-${BUILD}"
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
Var Answer
Var Kept
Var Lock
Var Damaged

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
!include "${FILES}"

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

!macro Common UN
; The question ("running" or "exposed", see guard.ps1) on the stack -> $R0 = "0" nothing found, "10" found, else no answer
Function ${UN}Guard
  Pop $R0
  InitPluginsDir
  File "/oname=$PLUGINSDIR\guard.ps1" "${GUARD}"
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_DO", w R0)'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_PROGRAM", w "$INSTDIR")'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_DATA", w "$DataHome")'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_GUARD", w "$PLUGINSDIR\guard.ps1")'
  nsExec::ExecToLog /TIMEOUT=300000 '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($$env:PADOS_SETUP_GUARD)))"'
  Pop $R0
FunctionEnd

; $Answer = "yes" a program runs from the folder or with the data, "no", or "unknown"
Function ${UN}LookForPrograms
  Push "running"
  Call ${UN}Guard
  StrCpy $Answer "unknown"
  ${If} $R0 == "0"
    StrCpy $Answer "no"
  ${ElseIf} $R0 == "10"
    StrCpy $Answer "yes"
  ${EndIf}
FunctionEnd

; Where the data is: from install.txt, or from its copy in the registry when install.txt is damaged.
Function ${UN}FindDataHome
  StrCpy $R0 "home"
  Call ${UN}ReadRecord
  StrCpy $DataHome $R1
  ${If} $DataHome == ""
    ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
    ${If} $R0 == $INSTDIR
      ReadRegStr $DataHome HKCU "${UNINSTALL_KEY}\$AppId" "PadosHome"
    ${EndIf}
  ${EndIf}
  ClearErrors
FunctionEnd

Function ${UN}Prepare
  SetShellVarContext current
  InitPluginsDir
  File "/oname=$PLUGINSDIR\PADOS.exe" "${LAUNCHER}"
FunctionEnd

; $Damaged = the file that the launcher named in its report, or ""
Function ${UN}ReadReport
  StrCpy $Damaged ""
  ClearErrors
  FileOpen $R2 "$PLUGINSDIR\report.txt" r
  ${IfNot} ${Errors}
    FileReadUTF16LE $R2 $R4  ; the code
    FileReadUTF16LE $R2 $Damaged
    FileClose $R2
    ${Do}
      StrCpy $R5 $Damaged 1 -1
      ${If} $R5 != "$\r"
      ${AndIf} $R5 != "$\n"
        ${ExitDo}
      ${EndIf}
      StrCpy $Damaged $Damaged -1
    ${Loop}
    Delete "$PLUGINSDIR\report.txt"
  ${EndIf}
  ClearErrors
FunctionEnd

; Two programs must not change the same folder. The file is open for this process alone and goes away with it, also when the
; process is killed. $Lock = -1 when another one has it.
Function ${UN}LockFolder
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\setup.lock", i 0x40000000, i 0, p 0, i 4, i 0x04000000, p 0) p .r9'
  StrCpy $Lock $9
FunctionEnd

Function ${UN}UnlockFolder
  System::Call 'kernel32::CloseHandle(p $Lock)'
FunctionEnd
!macroend
!insertmacro Common ""
!insertmacro Common "un."

Function .onInit
  Call Prepare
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
  ${AndIf} ${FileExists} "$R0\*.*"
    StrCpy $INSTDIR $R0
  ${EndIf}
  Call FindDataHome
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
  Exec '"$INSTDIR\PADOS.exe" open'
FunctionEnd

; ---- install ------------------------------------------------------------------------------------------------------------

; Refuses in words what Windows would refuse later with half of the files copied.
Function CheckLengths
  StrLen $R0 $INSTDIR
  ${If} $R0 > ${PROGRAM_MAX}
    !insertmacro Refuse "$(TextLongProgram)"
  ${EndIf}
  StrCpy $R1 $DataHome
  ${If} $R1 == ""
    ReadEnvStr $R1 PADOS_HOME
  ${EndIf}
  ${If} $R1 == ""
    StrCpy $R1 "$LOCALAPPDATA\PADOS"
  ${EndIf}
  StrLen $R0 $R1
  ${If} $R0 > ${HOME_MAX}
    !insertmacro Refuse "$(TextLongHome)"
  ${EndIf}
FunctionEnd

; Another setup is recognised before anything is looked at or written.
Function RefuseSecond
  ${If} ${FileExists} "$INSTDIR\setup.lock"
    Call LockFolder
    ${If} $Lock = -1
      !insertmacro Refuse "$(TextSecond)"
    ${EndIf}
    Call UnlockFolder
  ${EndIf}
FunctionEnd

; Refuses a folder with files of somebody else: the uninstaller deletes only what the setup made, and so must an upgrade.
; Outside the user's profile another account may have made the folder: it would stay its owner, and programs that it put
; there would run as this user. So there only the registered installation, or a folder that the setup makes itself, will do,
; and only where no other account can exchange a folder above it.
Function CheckFolder
  System::Call 'kernel32::GetFullPathNameW(w "$INSTDIR", i ${NSIS_MAX_STRLEN}, w .R0, p 0) i .R1'
  ${If} $R1 = 0
    !insertmacro Refuse "$(TextNotProtected)"
  ${EndIf}
  StrCpy $INSTDIR $R0
  Call CheckLengths
  Call RefuseSecond
  StrLen $R1 "$PROFILE\"
  StrCpy $R2 "$INSTDIR" $R1
  ${If} $R2 != "$PROFILE\"
    ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
    ${If} $R0 != $INSTDIR
    ${AndIf} ${FileExists} "$INSTDIR"
      !insertmacro Refuse "$(TextNewFolder)"
    ${EndIf}
    Push "exposed"
    Call Guard
    ${If} $R0 != "0"
      !insertmacro Refuse "$(TextNotProtected)"
    ${EndIf}
  ${EndIf}
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 == $INSTDIR  ; also when its install.txt is lost
  ${OrIf} ${FileExists} "$INSTDIR\install.txt"
    Return
  ${EndIf}
  ${DirState} "$INSTDIR" $R0
  ${If} $R0 = 1
    !insertmacro Refuse "$(TextFolder)"
  ${EndIf}
FunctionEnd

; The program stops itself. When it cannot even run (a damaged or half-copied installation), it is enough that nothing runs.
Function StopRunning
  ${Do}
    DetailPrint "$(TextStopping)"
    StrCpy $R9 "missing"
    ${If} ${FileExists} "$INSTDIR\package\runtime\python\pythonw.exe"
      ClearErrors
      ExecWait '${LAUNCH} stop --quiet' $R9
      ${If} ${Errors}
        StrCpy $R9 "missing"
      ${EndIf}
    ${EndIf}
    ${If} $R9 != "4"  ; 4 = PADOS answered that it could not
      Call LookForPrograms
      ${If} $Answer == "no"
        Return
      ${EndIf}
      ${If} $Answer == "unknown"
      ${AndIf} $R9 == "0"
        Return
      ${EndIf}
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
  nsExec::ExecToLog /TIMEOUT=300000 '"$SYSDIR\icacls.exe" "$INSTDIR" /inheritance:r /grant:r "$R3\$R4:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"'
  Pop $R0
  ${If} $R0 == "0"
    Push "exposed"  ; once more, now with the folder itself: somebody could have been faster
    Call Guard
  ${EndIf}
  ${If} $R0 != "0"
    !insertmacro Refuse "$(TextNotProtected)"
  ${EndIf}
FunctionEnd

; A virus scanner can hold a file of the folder for a moment.
!macro RenameSoon FROM TO
  ${For} $R0 1 20
    ClearErrors
    Rename "${FROM}" "${TO}"
    ${IfNot} ${Errors}
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
  ${If} $R0 > 20  ; asking for the error took it away
    SetErrors
  ${EndIf}
!macroend

!macro MoveAside NAME
  ${If} $Moved != "failed"
    RMDir /r "$INSTDIR\${NAME}.old"
    ${If} ${FileExists} "$INSTDIR\${NAME}\*.*"
      !insertmacro RenameSoon "$INSTDIR\${NAME}" "$INSTDIR\${NAME}.old"
      ${If} ${Errors}
        StrCpy $Moved "failed"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro MoveBack NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}.old\*.*"
    RMDir /r "$INSTDIR\${NAME}"
    !insertmacro RenameSoon "$INSTDIR\${NAME}.old" "$INSTDIR\${NAME}"
    ${If} ${Errors}
      StrCpy $Moved "stuck"
    ${EndIf}
  ${EndIf}
!macroend

; The same for the files beside the folders.
!macro FileAside NAME
  ${If} $Moved != "failed"
    Delete "$INSTDIR\${NAME}.old"
    ${If} ${FileExists} "$INSTDIR\${NAME}"
      !insertmacro RenameSoon "$INSTDIR\${NAME}" "$INSTDIR\${NAME}.old"
      ${If} ${Errors}
        StrCpy $Moved "failed"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro FileBack NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}.old"
    Delete "$INSTDIR\${NAME}"
    !insertmacro RenameSoon "$INSTDIR\${NAME}.old" "$INSTDIR\${NAME}"
    ${If} ${Errors}
      StrCpy $Moved "stuck"
    ${EndIf}
  ${EndIf}
!macroend

!macro DeleteFile NAME
  Delete "$INSTDIR\${NAME}"
!macroend

!macro DeleteOldFile NAME
  Delete "$INSTDIR\${NAME}.old"
!macroend

; From the checked folder to its place; for folders and files.
!macro MoveIn NAME
  ${If} $Moved != "failed"
    !insertmacro RenameSoon "${NEW}\${NAME}" "$INSTDIR\${NAME}"
    ${If} ${Errors}
      StrCpy $Moved "failed"
    ${EndIf}
  ${EndIf}
!macroend

; The complete old folders go back to their places. Only when all did, the mark goes; else the next setup tries again.
!macro MoveAllBack UN
Function ${UN}MoveAllBack
  StrCpy $Moved ""
  !insertmacro MoveBack "node"
  !insertmacro MoveBack "cli"
  !insertmacro MoveBack "package"
  !insertmacro MoveBack "postgres"
  !insertmacro EachFile FileBack
  ${If} $Moved == ""
    Delete "$INSTDIR\setup.pending"
  ${EndIf}
FunctionEnd
!macroend
!insertmacro MoveAllBack ""
!insertmacro MoveAllBack "un."

; A setup that was killed left complete old folders beside incomplete new ones. After this the version before works again.
Function FinishInterrupted
  ${IfNot} ${FileExists} "$INSTDIR\setup.pending"
    Return
  ${EndIf}
  Call LookForPrograms
  ${If} $Answer != "no"
    !insertmacro Refuse "$(TextNotStopped)"
  ${EndIf}
  Call MoveAllBack
  ${If} $Moved == "stuck"
    !insertmacro Refuse "$(TextInUse)"
  ${EndIf}
FunctionEnd

; On the disk before the first folder is moved.
Function WritePending
  ClearErrors
  FileOpen $R2 "$INSTDIR\setup.pending" w
  FileWrite $R2 "${VERSION}$\r$\n"
  System::Call 'kernel32::FlushFileBuffers(p $R2)'
  FileClose $R2
  ${If} ${Errors}
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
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

; Only the entries that WriteShortcuts makes, in both languages; the folder may have some that the user made.
!macro DeleteShortcut NAME
  Delete "$SMPROGRAMS\$AppId\${NAME}.lnk"
!macroend
!macro DeleteShortcuts
  !insertmacro DeleteShortcut "PADOS"
  !insertmacro BothLanguages DeleteShortcut
!macroend

Function WriteShortcuts
  StrCpy $R6 "$INSTDIR\PADOS.exe"
  CreateDirectory "$SMPROGRAMS\$AppId"
  SetOutPath "$INSTDIR"  ; the working directory of the shortcuts
  !insertmacro DeleteShortcuts  ; of an earlier setup in the other language
  CreateShortcut "$SMPROGRAMS\$AppId\PADOS.lnk" "$R6" "open" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextStatus).lnk" "$R6" "status" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextStop).lnk" "$R6" "stop" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextTerminal).lnk" "$INSTDIR\PADOS Terminal.cmd" "" "$INSTDIR\pados.ico"
  CreateShortcut "$SMPROGRAMS\$AppId\$(TextUninstall).lnk" "$INSTDIR\uninstall.exe"
  Delete "$SMSTARTUP\$AppId.lnk"
  ${If} $Autostart = 1
    CreateShortcut "$SMSTARTUP\$AppId.lnk" "$R6" "start --quiet" "$INSTDIR\pados.ico"
  ${EndIf}
FunctionEnd

Function WriteUninstallEntry
  StrCpy $R6 "${UNINSTALL_KEY}\$AppId"
  WriteRegStr HKCU $R6 "DisplayName" "$AppId"
  WriteRegStr HKCU $R6 "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU $R6 "DisplayIcon" "$INSTDIR\pados.ico"
  WriteRegStr HKCU $R6 "Publisher" "PADOS"
  WriteRegStr HKCU $R6 "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU $R6 "PadosHome" "$DataHome"
  WriteRegStr HKCU $R6 "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU $R6 "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU $R6 "NoModify" 1
  WriteRegDWORD HKCU $R6 "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $R0 $R1 $R2
  IntFmt $R0 "0x%08X" $R0
  WriteRegDWORD HKCU $R6 "EstimatedSize" "$R0"
FunctionEnd

; A first installation can be repaired and uninstalled from its first file on.
Function WriteFirst
  ${If} ${FileExists} "$INSTDIR\install.txt"
  ${AndIf} ${FileExists} "$INSTDIR\uninstall.exe"
    Return
  ${EndIf}
  WriteUninstaller "$INSTDIR\uninstall.exe"
  Call WriteRecord
  Call WriteUninstallEntry
FunctionEnd

; Every file of the new version is compared with the list before anything of the version before is touched.
Function CheckNew
  DetailPrint "$(TextChecking)"
  ClearErrors
  ExecWait '"$PLUGINSDIR\PADOS.exe" --root "${NEW}" --report "$PLUGINSDIR\report.txt" check --quiet' $R9
  ${If} ${Errors}
  ${OrIf} $R9 != "0"
    Call ReadReport
    !insertmacro Refuse "$(TextBadCopy)"
  ${EndIf}
FunctionEnd

Section "PADOS"
  Call CheckFolder
  CreateDirectory "$INSTDIR"
  Call LockFolder
  ${If} $Lock = -1
    !insertmacro Refuse "$(TextSecond)"
  ${EndIf}
  Call FinishInterrupted
  Call StopRunning
  Call ProtectFolder
  Call WriteFirst
  SetOutPath "${NEW}"
  ClearErrors
  File /r "${STAGE}\*.*"
  SetOutPath "$INSTDIR"
  ${If} ${Errors}
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
  Call CheckNew
  Call WritePending
  StrCpy $Moved ""
  !insertmacro MoveAside "node"
  !insertmacro MoveAside "cli"
  !insertmacro MoveAside "package"
  !insertmacro MoveAside "postgres"
  !insertmacro EachFile FileAside
  !insertmacro MoveIn "node"
  !insertmacro MoveIn "cli"
  !insertmacro MoveIn "package"
  !insertmacro MoveIn "postgres"
  !insertmacro EachFile MoveIn
  ${If} $Moved == "failed"
    Call MoveAllBack
    !insertmacro Refuse "$(TextInUse)"
  ${EndIf}
  RMDir "${NEW}"
  ClearErrors
  WriteUninstaller "$INSTDIR\uninstall.exe"
  Call WriteRecord
  ${If} ${Errors}
    Call MoveAllBack
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
  Delete "$INSTDIR\setup.pending"  ; from here on the new version counts, and what is left of the old one is waste
  RMDir /r "$INSTDIR\node.old"
  RMDir /r "$INSTDIR\cli.old"
  RMDir /r "$INSTDIR\package.old"
  RMDir /r "$INSTDIR\postgres.old"
  !insertmacro EachFile DeleteOldFile
  Call WriteShortcuts
  Call WriteUninstallEntry
  Call UnlockFolder  ; the last page can start PADOS
  SetErrorLevel 0
SectionEnd

; ---- uninstall ----------------------------------------------------------------------------------------------------------

Function un.onInit
  Call un.Prepare
  StrCpy $R0 "appid"
  Call un.ReadRecord
  StrCpy $AppId $R1
  !insertmacro CheckAppId
  ${If} $AppId == ""
    !insertmacro Refuse "$(TextNoRecord)"
  ${EndIf}
  Call un.FindDataHome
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

; What to do with the answer $R9 of the program: go on, go on and say that the data is kept ($Kept), or end here.
Function un.CheckStopped
  ${If} $R9 == "4"
    !insertmacro Refuse "$(TextNotRemoved)"
  ${EndIf}
  Call un.LookForPrograms
  ${If} $Answer == "unknown"
  ${AndIf} $R9 != "0"
  ${AndIf} $R9 != "3"
    StrCpy $Answer "yes"
  ${EndIf}
  ${If} $Answer == "yes"
    !insertmacro Refuse "$(TextNotRemoved)"
  ${EndIf}
  ${If} $DeleteData = 0
    Return
  ${EndIf}
  ${If} $R9 == "3"
    StrCpy $Kept "yes"
    MessageBox MB_OK|MB_ICONINFORMATION "$(TextDataShared)" /SD IDOK
    Return
  ${EndIf}
  StrCpy $R1 $DataHome
  ${If} $R1 == ""
    ReadEnvStr $R1 PADOS_HOME
  ${EndIf}
  ${If} $R1 == ""
    StrCpy $R1 "$LOCALAPPDATA\PADOS"
  ${EndIf}
  ${If} $R9 != "0"
  ${OrIf} ${FileExists} "$R1\config\pados.env"
    StrCpy $Kept "yes"  ; a damaged program deletes nothing
    MessageBox MB_OK|MB_ICONEXCLAMATION "$(TextDataKept)" /SD IDOK
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Call un.LockFolder
  ${If} $Lock = -1
    !insertmacro Refuse "$(TextSecond)"
  ${EndIf}
  DetailPrint "$(TextStopping)"
  ClearErrors
  ${If} $DeleteData = 1
    ExecWait '${LAUNCH} delete-data --yes --quiet' $R9
  ${Else}
    ExecWait '${LAUNCH} stop --quiet' $R9
  ${EndIf}
  ${If} ${Errors}
    StrCpy $R9 "missing"
  ${EndIf}
  Call un.ReadReport
  Call un.CheckStopped
  Call un.MoveAllBack  ; what a killed setup left lies under the usual names again
  ; Only the folders and files that the setup makes; anything else in the folder stays.
  RMDir /r "$INSTDIR\node"
  RMDir /r "$INSTDIR\cli"
  RMDir /r "$INSTDIR\package"
  RMDir /r "$INSTDIR\postgres"
  !insertmacro EachFile DeleteFile
  Delete "$INSTDIR\pados-start.log"
  Delete "$INSTDIR\install.txt"
  !insertmacro DeleteShortcuts
  Delete "$INSTDIR\uninstall.exe"
  Call un.UnlockFolder
  RMDir "$INSTDIR"
  RMDir "$SMPROGRAMS\$AppId"
  Delete "$SMSTARTUP\$AppId.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}\$AppId"
  SetErrorLevel 0
  ${If} $Kept == "yes"
    SetErrorLevel 3
  ${EndIf}
SectionEnd
