; SPDX-License-Identifier: AGPL-3.0-only
; The Windows setup program of PADOS: for one account, without administrator rights. build_installer.py runs makensis with
;   STAGE (folder with everything to install), OUT, VERSION, VERSION4 (a.b.c.d), ICON,
;   TEXTS, COMMON, REMOVAL, COPYING and STRAYS (parts of this script), FILES (macro EachFile: the files beside the four folders), GUARD (guard.ps1), LAUNCHER (PADOS.exe), BUILD (names this
;   very content), PROGRAM_MAX and HOME_MAX (longest path of the program folder and of the data folder), NEEDED_MB (space on the disk for STAGE)
;
; Silent use:  setup.exe /S [/APPID=name] [/HOME=folder] [/AUTOSTART=yes|no] [/D=folder]      (/D last, without quotes)
;              uninstall.exe /S [/DELETEDATA=yes]
; Exit codes:  0 done, 1 cancelled, 2 refused or failed (the earlier version is still there),
;              (uninstall: also when a part of the program could not be deleted; the message names it, and it can be tried again.
;              With _?=folder, which waits for the end, uninstall.exe itself stays: a program cannot delete its own file)
;              3 (uninstall) the program is gone, and the data was kept although its deletion was asked for
;
; The new version is copied to a folder of its own (new-BUILD, or another number when a program uses what is there) and every file of it is compared with pados-files.txt. Only then
; the folders change places (launcher/switch.c). setup.pending exists from the first change until the last: what a killed setup left
; is then undone by the next setup or the next start of PADOS. Mixed or half-copied files never start, because every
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
!define TRIES 60  ; each half a second, for a file that another program uses; the same time as in launcher/check.c for the setup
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
Var Answer
Var Kept
Var Lock
Var Damaged
Var Leftovers
Var Reason
Var GuardSaid
Var HomeKnown
Var Held
Var NewName  ; the folder in $INSTDIR for the copy of the new version
Var Made  ; "yes": this setup made the program folder
Var Helper  ; the open file of the launcher that this setup uses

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
!include "${STRAYS}"
!insertmacro LookForLeftovers ""
!insertmacro LookForLeftovers "un."
!insertmacro WhoseLink ""
!insertmacro WhoseLink "un."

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

!include "${COMMON}"
!include "${REMOVAL}"
!include "${COPYING}"

Function .onGUIEnd  ; a person who cancels
  Call CloseHelper
FunctionEnd

Function un.onGUIEnd
  Call un.CloseHelper
FunctionEnd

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
  StrCpy $OldPlace $R0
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
  StrCpy $LinkFile "$SMSTARTUP\$AppId.lnk"
  Call WhoseLink
  ${If} $LinkOwner != ""
  ${AndIf} $LinkOwner != "other"  ; also one that another program holds now: WriteLink asks again whose it is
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

Function HomeInR1
  StrCpy $R1 $DataHome
  ${If} $R1 == ""
    ReadEnvStr $R1 PADOS_HOME
  ${EndIf}
  ${If} $R1 == ""
    StrCpy $R1 "$LOCALAPPDATA\PADOS"
  ${EndIf}
FunctionEnd

; Ends the setup when folders could not go back. When only the note itself is held ($Damaged), all of them are back, and the version before is whole.
Function RefuseHalf
  ${If} $R9 == "47"  ; HALF_DONE in launcher.c
  ${AndIf} ${FileExists} "$INSTDIR\setup.pending"
  ${AndIf} $Damaged != "setup.pending"
    !insertmacro Refuse "$(TextHalf)"
  ${EndIf}
FunctionEnd

; After a helper of this setup that did not do its work: names the file that it reported, or itself when it could not even say that.
Function RefuseReported
  Call ReadFailure
  ${If} $Damaged == "$PLUGINSDIR\PADOS.exe"
    !insertmacro Refuse "$(TextHelper)"
  ${EndIf}
  Call RefuseHalf
  ${If} $R4 == "FILE_IN_USE$\r$\n"  ; the code, from ReadReport
    !insertmacro Refuse "$(TextInUse) ($Damaged)"
  ${EndIf}
  !insertmacro Refuse "$(TextNotUsed) ($Damaged)"
FunctionEnd

; A new installation only: one that exists has shown that it works there, or uses another PostgreSQL.
Function CheckNames
  Call HomeInR1
  ClearErrors
  ExecWait '${LAUNCH} names "$R1\."' $R9
  ${If} ${Errors}
    Call RefuseReported
  ${EndIf}
  ${If} $R9 = 49
    Call ReadReport
    !insertmacro Refuse "$(TextNames)"
  ${EndIf}
FunctionEnd

; Refuses in words what Windows would refuse later with half of the files copied.
Function CheckLengths
  StrLen $R0 $INSTDIR
  ${If} $R0 > ${PROGRAM_MAX}
    !insertmacro Refuse "$(TextLongProgram)"
  ${EndIf}
  Call HomeInR1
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
      !insertmacro RefuseLock
    ${EndIf}
    Call UnlockFolder
  ${EndIf}
FunctionEnd

; The person may have chosen the folder of another installation: its data folder counts. When nobody knows which one that is, PADOS must
; not start with the usual one.
Function SettleHome
  StrCpy $R8 $DataHome
  Call FindDataHome
  ${If} $HomeKnown == "no"
  ${AndIf} $R8 == ""
    !insertmacro Refuse "$(TextNoHome)"
  ${EndIf}
  ${If} $DataHome == ""
    StrCpy $DataHome $R8
  ${ElseIf} $R8 != ""
  ${AndIf} $R8 != $DataHome
    !insertmacro Refuse "$(TextOtherHome)"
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
  StrCpy $R9 "nothing yet"  ; for the log, see Guard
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
  Call SettleHome
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 == $INSTDIR  ; also when its install.txt is lost
    Return
  ${EndIf}
  Call KnowPados
  ${If} $R0 == "yes"
    Return
  ${EndIf}
  Call LookForForeignFiles
  ${If} $R0 != ""
    !insertmacro Refuse "$(TextFolder) ($R0)"
  ${EndIf}
  Call CheckNames
FunctionEnd

; The program stops itself; when a file of it is damaged, the launcher of this setup stops it (launcher/halt.c).
Function StopRunning
  ${Do}
    DetailPrint "$(TextStopping)"
    StrCpy $R9 "missing"
    ${If} ${FileExists} "$INSTDIR\package\*.*"
    ${OrIf} ${FileExists} "$INSTDIR\postgres\*.*"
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
    Push "$(TextNotStopped) (PADOS answered $R9)"
    Call WriteReason
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(TextNotStopped)" /SD IDCANCEL IDRETRY again
    Call CloseHelper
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

; A setup that was killed left some folders of the version before beside some of the new one. After this the version before works again.
Function FinishInterrupted
  ${IfNot} ${FileExists} "$INSTDIR\setup.pending"
    Return
  ${EndIf}
  Call LookForPrograms
  ${If} $Answer != "no"
    !insertmacro Refuse "$(TextNotStopped)"
  ${EndIf}
  Call Undo
  ${If} $R9 != "0"
    Call RefuseReported
  ${EndIf}
FunctionEnd

; launcher/switch.c moves the folders, checks every file once more in its place, and undoes all of it when one step fails.
Function Switch
  ClearErrors
  ExecWait '${LAUNCH} switch $NewName' $R9
  ${If} ${Errors}
  ${OrIf} $R9 != "0"
    Call RefuseReported
  ${EndIf}
FunctionEnd

; First beside it, then in one step in its place: a half-written one would name no data folder, or another one. The last line says that
; it is complete (launcher/record.c). The error flag says whether it is there.
Function WriteRecord
  ClearErrors
  FileOpen $R2 "$INSTDIR\install.txt.new" w
  ${If} ${Errors}
    Return
  ${EndIf}
  FileWriteUTF16LE /BOM $R2 "version=${VERSION}$\r$\n"
  FileWriteUTF16LE $R2 "appid=$AppId$\r$\n"
  ${If} $DataHome != ""
    FileWriteUTF16LE $R2 "home=$DataHome$\r$\n"
  ${EndIf}
  FileWriteUTF16LE $R2 "complete=yes$\r$\n"
  FileClose $R2
  ${If} ${Errors}
    Return
  ${EndIf}
  ${For} $R3 1 ${TRIES}  ; a virus scanner can hold it for a moment
    System::Call 'kernel32::MoveFileExW(w "$INSTDIR\install.txt.new", w "$INSTDIR\install.txt", i 9) i .R2'  ; REPLACE, WRITE_THROUGH
    ${If} $R2 != 0
      ClearErrors
      Return
    ${EndIf}
    Sleep 500
  ${Next}
  SetErrors
FunctionEnd

; From here on the new version counts. While setup.pending is there, the next start would undo it: so it must be gone.
Function Finish
  ${For} $R0 1 ${TRIES}
    Delete "$INSTDIR\setup.pending"
    ${IfNot} ${FileExists} "$INSTDIR\setup.pending"
      ClearErrors
      Return
    ${EndIf}
    Sleep 500
  ${Next}
  Call Undo
  Call ReadReport
  Call RefuseHalf
  !insertmacro Refuse "$(TextInUse) (setup.pending)"
FunctionEnd

; File /r writes through a junction, and the folder of an earlier try can have one.
Function ClearWay
  ClearErrors
  ExecWait '${LAUNCH} links $NewName' $R9
  ${If} ${Errors}
  ${OrIf} $R9 != "0"
    Call UnlockFolder
    ${If} $Made == "yes"
      RMDir "$INSTDIR"  ; only when it is empty
    ${EndIf}
    Call RefuseReported
  ${EndIf}
FunctionEnd

Function WriteShortcuts
  StrCpy $R6 "$INSTDIR\PADOS.exe"
  CreateDirectory "$SMPROGRAMS\$AppId"
  SetOutPath "$INSTDIR"  ; the working directory of the shortcuts
  StrCpy $LinksKept ""
  !insertmacro DeleteShortcuts ""  ; of an earlier setup in the other language
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\PADOS.lnk" "$R6" "open" "$INSTDIR\pados.ico"
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\$(TextStatus).lnk" "$R6" "status" "$INSTDIR\pados.ico"
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\$(TextStop).lnk" "$R6" "stop" "$INSTDIR\pados.ico"
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\$(TextSetUpAi).lnk" "$INSTDIR\Set up AI.cmd" "" "$INSTDIR\pados.ico"
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\$(TextTerminal).lnk" "$INSTDIR\PADOS Terminal.cmd" "" "$INSTDIR\pados.ico"
  !insertmacro WriteLink "$SMPROGRAMS\$AppId\$(TextUninstall).lnk" "$INSTDIR\uninstall.exe" "" ""
  StrCpy $LinkFile "$SMSTARTUP\$AppId.lnk"
  Call DeleteOurLink
  ${If} $Autostart = 1
    !insertmacro WriteLink "$SMSTARTUP\$AppId.lnk" "$R6" "start --quiet" "$INSTDIR\pados.ico"
  ${ElseIf} $LinkOwner == "unknown"
  ${OrIf} $LinkOwner == "busy"
    StrCpy $LinksKept "$LinksKept$\r$\n$LinkFile"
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
  DeleteRegValue HKCU $R6 "DataDeleted"  ; of an uninstallation that did not finish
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
  Call WriteRecord  ; first: it proves whose the other one is, also when that is cut
  WriteUninstaller "$INSTDIR\uninstall.exe"
  Call WriteUninstallEntry
FunctionEnd

; Every file of the new version is compared with the list before anything of the version before is touched.
Function CheckNew
  DetailPrint "$(TextChecking)"
  ClearErrors
  ExecWait '"$PLUGINSDIR\PADOS.exe" --root "$INSTDIR\$NewName" --report "$PLUGINSDIR\report.txt" check --flush --quiet' $R9
  ${If} ${Errors}
  ${OrIf} $R9 != "0"
    Call ReadFailure
    ${If} $Damaged == "$PLUGINSDIR\PADOS.exe"
      !insertmacro Refuse "$(TextHelper)"
    ${EndIf}
    ${If} $R4 == "FILE_IN_USE$\r$\n"  ; the code, from ReadReport
      !insertmacro Refuse "$(TextNewInUse)"
    ${EndIf}
    !insertmacro Refuse "$(TextBadCopy)"
  ${EndIf}
FunctionEnd

; $Held = "uninstall.exe" when a program uses it: with a full disk nobody should look for one.
Function LookAtUninstaller
  StrCpy $Held ""
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\uninstall.exe", i 0x40000000, i 0, p 0, i 3, i 0, p 0) p .R1 ?e'  ; GENERIC_WRITE
  Pop $R2
  ${If} $R1 != -1
    System::Call 'kernel32::CloseHandle(p R1)'
  ${ElseIf} $R2 = 32
    StrCpy $Held "uninstall.exe"
  ${EndIf}
FunctionEnd

Section "PADOS"
  Call CheckFolder
  Call CheckSpace
  StrCpy $Made "no"
  ${IfNot} ${FileExists} "$INSTDIR\*.*"
    StrCpy $Made "yes"
  ${EndIf}
  CreateDirectory "$INSTDIR"
  Call LockFolder
  ${If} $Lock = -1
    !insertmacro RefuseLock
  ${EndIf}
  Call FinishInterrupted
  Call StopRunning
  Call ProtectFolder
  StrCpy $NewName "new-${BUILD}"
  Call ClearWay  ; the first helper that must work: before anything is written
  Call WriteFirst
  Call LookAtNew
  ${Do}
    StrCpy $R8 "fresh"
    ${If} ${FileExists} "$INSTDIR\$NewName\*.*"
      StrCpy $R8 "left by an earlier run"
    ${EndIf}
    SetOutPath "$INSTDIR\$NewName"
    ClearErrors
    SetOverwrite try  ; a file in use sets the error flag, and no window of NSIS asks about it
    File /r "${STAGE}\*.*"
    SetOverwrite on
    SetOutPath "$INSTDIR"
    ${IfNot} ${Errors}
      ${ExitDo}
    ${EndIf}
    ${If} $R8 == "fresh"
      ${If} $NewName != "new-${BUILD}"  ; this run made it, and no later run would use it again: without this every try left another half copy
        ClearErrors
        ExecWait '${LAUNCH} links $NewName' $R9  ; the deletion goes through a junction
        ${IfNot} ${Errors}
        ${AndIf} $R9 == "0"
          RMDir /r "$INSTDIR\$NewName"
        ${EndIf}
      ${EndIf}
      !insertmacro Refuse "$(TextNotCopied)"
    ${EndIf}
    Call FreshName
  ${Loop}
  Call CheckNew
  Call Switch  ; setup.pending exists from here on: a setup that ends now is undone by the next start
  RMDir "$INSTDIR\$NewName"
  ${For} $R0 1 ${TRIES}  ; a virus scanner can still read the one that WriteFirst wrote
    ClearErrors
    WriteUninstaller "$INSTDIR\uninstall.exe"
    ${IfNot} ${Errors}
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
  Call WriteRecord
  ${If} ${Errors}
  ${OrIf} $R0 > ${TRIES}
    Call LookAtUninstaller
    Call Undo
    Call ReadReport
    Call RefuseHalf
    ${If} $Held != ""
      !insertmacro Refuse "$(TextInUse) ($Held)"
    ${EndIf}
    !insertmacro Refuse "$(TextNotCopied)"
  ${EndIf}
  Call Finish
  Call RemoveLinks
  ${If} $R9 == "0"
  RMDir /r "$INSTDIR\node.old"
  RMDir /r "$INSTDIR\cli.old"
  RMDir /r "$INSTDIR\package.old"
  RMDir /r "$INSTDIR\postgres.old"
  ${EndIf}
  !insertmacro EachFile DeleteOldFile
  Call WriteShortcuts
  Call WriteUninstallEntry
  ${If} $LinksKept != ""
    Push "$(TextLinksKept)"
    Call WriteReason
    MessageBox MB_OK|MB_ICONINFORMATION "$(TextLinksKept)" /SD IDOK
  ${EndIf}
  Call SayLeftovers
  Call UnlockFolder  ; the last page can start PADOS
  Call CloseHelper
  SetErrorLevel 0
SectionEnd

; ---- uninstall ----------------------------------------------------------------------------------------------------------
Function un.onInit
  Call un.Prepare
  StrCpy $AppId ""
  StrCpy $R0 "complete"
  Call un.ReadRecord
  ${If} $R1 == "yes"
    StrCpy $R0 "appid"
    Call un.ReadRecord
    StrCpy $AppId $R1
  ${EndIf}
  !insertmacro CheckAppId
  ${If} $AppId == ""
    !insertmacro Refuse "$(TextNoRecord)"
  ${EndIf}
  Call un.FindDataHome
  Call un.ReadDataState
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
  ${If} $DataState == "all"
    Abort  ; there is nothing to ask any more
  ${EndIf}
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
  Call un.LockFolder
  ${If} $Lock = -1
    !insertmacro RefuseLock
  ${EndIf}
  DetailPrint "$(TextStopping)"
  Call un.ReadDataState
  Call un.FindStart
  ClearErrors
  ExecWait '${LAUNCH} stop --quiet' $R9
  ${If} ${Errors}
    StrCpy $R9 "missing"
  ${EndIf}
  Call un.ReadReport
  Call un.CheckRuns
  Call un.Undo  ; what a killed setup left lies under the usual names again
  Call un.RemoveLinks
  ${If} $R9 != "0"
    Call un.ReadFailure
    Call un.RefuseLeft
  ${EndIf}
  Call un.LookForUsed  ; before the data goes: a program file in use refuses while nothing at all is lost
  ; setup.lock is held since the beginning: no PADOS of this folder starts between the two. delete-data itself stops PADOS once more, for one
  ; that another folder started with the same data, and refuses when it cannot.
  ${If} $DeleteData = 1
    Call un.NoteBefore
    ClearErrors
    ExecWait '${LAUNCH} delete-data --yes --quiet' $R9
    ${If} ${Errors}
      StrCpy $R9 "missing"
    ${EndIf}
    Call un.NoteDeletion
    Call un.ReadReport
    Call un.CheckRuns
    Call un.RefusePart
    Call un.LookForUsed  ; the deletion can have taken minutes. Before CheckData, which can say that the program is removed now
  ${EndIf}
  Call un.CheckData
  ${For} $R8 1 ${TRIES}  ; a virus scanner can hold a file for a moment
  ; Only the folders and files that the setup makes; anything else in the folder stays.
  RMDir /r "$INSTDIR\node"
  RMDir /r "$INSTDIR\cli"
  RMDir /r "$INSTDIR\package"
  RMDir /r "$INSTDIR\postgres"
  !insertmacro EachFile DeleteFile
  !insertmacro EachFile DeleteOldFile
  !insertmacro DeleteShortcuts "un."
  Delete "$INSTDIR\pados-start.log"
  Delete "$INSTDIR\install.txt.new"
  Delete "$INSTDIR\setup.switch"
    StrCpy $Damaged ""
    !insertmacro NameLeft "node"
    !insertmacro NameLeft "cli"
    !insertmacro NameLeft "package"
    !insertmacro NameLeft "postgres"
    !insertmacro EachFile NameLeft
    !insertmacro EachFile NameOldLeft
    !insertmacro NameLeftShortcuts
    !insertmacro NameLeft "pados-start.log"
    !insertmacro NameLeft "install.txt.new"
    !insertmacro NameLeft "setup.switch"
    ${If} $Damaged == ""
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
  ${If} $Damaged == ""
    Call un.RemoveStart
  ${EndIf}
  ${If} $Damaged == ""
    Call un.RemoveLast
  ${EndIf}
  ${If} $Damaged != ""  ; the entry in the list of programs and the uninstaller stay, so that it can be tried again
    Call un.RefuseLeft
  ${EndIf}
  Call un.SayLeftovers
  Call un.UnlockFolder
  Call un.WaitForLast
  RMDir "$INSTDIR"
  RMDir "$SMPROGRAMS\$AppId"
  DeleteRegKey HKCU "${UNINSTALL_KEY}\$AppId"
  ${If} $Damaged != ""
    !insertmacro Refuse "$(TextStays)"
  ${EndIf}
  Call un.CloseHelper
  SetErrorLevel 0
  ${If} $Kept == "yes"
    SetErrorLevel 3
  ${EndIf}
SectionEnd
