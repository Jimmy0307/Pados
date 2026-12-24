; SPDX-License-Identifier: AGPL-3.0-only
; What the setup and the uninstaller share. No way out without a reason in %TEMP%\PADOS-setup.log: also a silent run must be explainable.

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
!macro DeleteFile NAME
  Delete "$INSTDIR\${NAME}"
!macroend

!macro DeleteOldFile NAME
  Delete "$INSTDIR\${NAME}.old"
!macroend

!macro NameLeft NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}"
    StrCpy $Damaged "${NAME}"
  ${EndIf}
!macroend

!macro NameOldLeft NAME
  !insertmacro NameLeft "${NAME}.old"
!macroend

!insertmacro ReadRecord ""
!insertmacro ReadRecord "un."

!macro Refuse TEXT
  StrCpy $Reason "${TEXT}"  ; now: the functions below use the same registers
  !ifdef __UNINSTALL__
    Call un.LogLeftovers
    Push $Reason
    Call un.WriteReason
    Call un.CloseHelper
  !else
    Call LogLeftovers
    Push $Reason
    Call WriteReason
    Call CloseHelper
  !endif
  MessageBox MB_OK|MB_ICONSTOP "$Reason" /SD IDOK
  SetErrorLevel 2
  Quit
!macroend

!macro RefuseLock
  ${If} $Held != ""
    !insertmacro Refuse "$(TextHeld)"
  ${EndIf}
  !insertmacro Refuse "$(TextSecond)"
!macroend

!macro Common UN
; Without a window (/S) this is the only place that says why: %TEMP%\PADOS-setup.log
Function ${UN}WriteReason
  Exch $0
  Push $8
  ${For} $8 1 20  ; two setups can write at the same moment, and Windows opens it for one at a time
    ClearErrors
    FileOpen $9 "$TEMP\PADOS-setup.log" a
    ${IfNot} ${Errors}
      ${ExitFor}
    ${EndIf}
    Sleep 50
  ${Next}
  FileSeek $9 0 END
  FileWriteUTF16LE /BOM $9 "${VERSION} $INSTDIR: $0$\r$\n"
  FileClose $9
  Pop $8
  Pop $0
FunctionEnd

Function ${UN}LogLeftovers
  Call ${UN}LookForLeftovers
  ${If} $Leftovers != ""
    Push "$(TextLeftovers)"
    Call ${UN}WriteReason
  ${EndIf}
FunctionEnd

Function ${UN}SayLeftovers
  Call ${UN}LogLeftovers
  ${If} $Leftovers != ""
    MessageBox MB_OK|MB_ICONINFORMATION "$(TextLeftovers)" /SD IDOK
  ${EndIf}
FunctionEnd

; What guard.ps1 wrote into its file replaces what it printed: the console has not every character, a folder name can have.
Function ${UN}ReadGuardSaid
  Push $R1
  Push $R2
  Push $R3
  StrCpy $R3 ""
  ClearErrors
  FileOpen $R1 "$PLUGINSDIR\guard-said.txt" r
  ${IfNot} ${Errors}
    ${Do}
      ClearErrors
      FileReadUTF16LE $R1 $R2
      ${If} ${Errors}
        ${ExitDo}
      ${EndIf}
      StrCpy $R3 "$R3$R2"
    ${Loop}
    FileClose $R1
  ${EndIf}
  ${If} $R3 != ""
    StrCpy $GuardSaid $R3
  ${EndIf}
  ClearErrors
  Pop $R3
  Pop $R2
  Pop $R1
FunctionEnd

; The question ("running" or "exposed", see guard.ps1) on the stack -> $R0 = "0" nothing found, "10" found, else no answer
Function ${UN}Guard
  Pop $R0
  InitPluginsDir
  File "/oname=$PLUGINSDIR\guard.ps1" "${GUARD}"
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_DO", w R0)'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_PROGRAM", w "$INSTDIR")'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_DATA", w "$DataHome")'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_GUARD", w "$PLUGINSDIR\guard.ps1")'
  System::Call 'kernel32::SetEnvironmentVariableW(w "PADOS_SETUP_SAID", w "$PLUGINSDIR\guard-said.txt")'
  Delete "$PLUGINSDIR\guard-said.txt"
  nsExec::ExecToStack /TIMEOUT=300000 '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($$env:PADOS_SETUP_GUARD)))"'
  Pop $R0
  Pop $GuardSaid
  Call ${UN}ReadGuardSaid
  ${If} $R0 != "0"
    DetailPrint "$GuardSaid"
    Push "guard.ps1 answered $R0 (PADOS answered $R9): $GuardSaid"
    Call ${UN}WriteReason
  ${EndIf}
FunctionEnd

; $Answer = "yes" a program runs from the folder or with the data, "no", or "unknown"
Function ${UN}LookForPrograms
  ${For} $R7 1 2  ; Windows gives no answer sometimes; then it is asked once more
    Push "running"
    Call ${UN}Guard
    StrCpy $Answer "unknown"
    ${If} $R0 == "0"
      StrCpy $Answer "no"
    ${ElseIf} $R0 == "10"
      StrCpy $Answer "yes"
    ${EndIf}
    ${If} $Answer != "unknown"
      ${ExitFor}
    ${EndIf}
  ${Next}
FunctionEnd

; Where the data is: from install.txt, or from its copy in the registry when install.txt is missing or not complete.
; $HomeKnown = "no" when there is an install.txt and nothing says which data folder it meant.
Function ${UN}FindDataHome
  StrCpy $HomeKnown "yes"
  StrCpy $DataHome ""
  StrCpy $R0 "complete"
  Call ${UN}ReadRecord
  ${If} $R1 == "yes"
    StrCpy $R0 "home"
    Call ${UN}ReadRecord
    StrCpy $DataHome $R1
  ${Else}
    ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
    ClearErrors
    ${If} $R0 == $INSTDIR
      ReadRegStr $DataHome HKCU "${UNINSTALL_KEY}\$AppId" "PadosHome"
    ${Else}
      SetErrors
    ${EndIf}
    ${If} ${Errors}
    ${AndIf} ${FileExists} "$INSTDIR\install.txt"
      StrCpy $HomeKnown "no"
    ${EndIf}
  ${EndIf}
  ClearErrors
FunctionEnd

; The folder for the helpers and plug-ins of this process. InitPluginsDir finds a free name with a file, deletes the file and makes the folder,
; and takes a folder that is there meanwhile for its own. So two setups that start at the same moment could get the same folder, and the
; first one to end deleted the helpers of the other. So PADOS setups do this one after the other: Windows opens this file for writing only
; once at a time, and frees it when the process ends, however it ends. No plug-in may be used before, for that makes the folder, too.
Function ${UN}MakePluginsDir
  StrCpy $Damaged "$TEMP\PADOS-setup.turn"
  SetFileAttributes "$Damaged" NORMAL
  ${For} $R0 1 600
    ClearErrors
    FileOpen $R1 "$Damaged" w
    ${IfNot} ${Errors}
      ${ExitFor}
    ${EndIf}
    Sleep 50
  ${Next}
  ${If} $R0 > 600
    !insertmacro Refuse "$(TextTurn)"
  ${EndIf}
  InitPluginsDir
  FileClose $R1
  Delete "$Damaged"
  StrCpy $Damaged ""
FunctionEnd

; The setup of another product does not wait for its turn. If it ever got the same folder, it could not delete this one: the launcher is open
; here until the end, so it stays, and with it the folder. The other helpers are written again before each use.
Function ${UN}Prepare
  SetShellVarContext current
  Call ${UN}MakePluginsDir
  File "/oname=$PLUGINSDIR\PADOS.exe" "${LAUNCHER}"
  ClearErrors
  FileOpen $Helper "$PLUGINSDIR\PADOS.exe" r
  ${If} ${Errors}
    StrCpy $Damaged "$PLUGINSDIR\PADOS.exe"
    !insertmacro Refuse "$(TextHelper)"
  ${EndIf}
FunctionEnd

; At every end: a file that is open cannot be deleted, not even by this program.
Function ${UN}CloseHelper
  ${If} $Helper != ""
    FileClose $Helper
    StrCpy $Helper ""
  ${EndIf}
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

; After a launcher that failed. Without a report it did not start, or did not end as it should: then the file is the launcher itself.
Function ${UN}ReadFailure
  Call ${UN}ReadReport
  ${If} $Damaged == ""
    StrCpy $Damaged "$PLUGINSDIR\PADOS.exe"
  ${EndIf}
FunctionEnd

; What a killed setup moved goes back to its place. $R9 = "0" when nothing is left to undo.
Function ${UN}Undo
  ClearErrors
  ExecWait '${LAUNCH} undo' $R9
  ${If} ${Errors}
    StrCpy $R9 "missing"
  ${EndIf}
FunctionEnd

; The deletion of a folder goes through a junction in it, too: so there must be none. $R9 = "0" when there is none any more.
Function ${UN}RemoveLinks
  ClearErrors
  ExecWait '${LAUNCH} links' $R9
  ${If} ${Errors}
    StrCpy $R9 "missing"
  ${EndIf}
FunctionEnd

; Two programs must not change the same folder. The file is open for this process alone and goes away with it, also when the
; process is killed. The child of a killed setup can still move folders; it has setup.switch open (launcher/locks.c), and nothing starts
; before it has ended. $Lock = -1 when another one is at work; $Held then names the file when the reason is that file and no other setup.
Function ${UN}LockFolder
  StrCpy $Held ""
  SetFileAttributes "$INSTDIR\setup.lock" NORMAL  ; Windows deletes no read-only file
  SetFileAttributes "$INSTDIR\setup.switch" NORMAL
  ClearErrors
  ${For} $R0 1 10  ; a virus scanner can hold the file of a setup that has just ended
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\setup.lock", i 0x40000000, i 0, p 0, i 4, i 0x04000000, p 0) p .r9'
    StrCpy $Lock $9
    ${If} $Lock != -1
      ${ExitFor}
    ${EndIf}
    Sleep 300
  ${Next}
  ${If} $Lock = -1
    ${If} ${FileExists} "$INSTDIR\setup.lock\*.*"
      StrCpy $Held "setup.lock"
    ${EndIf}
    Return
  ${EndIf}
  ${For} $R0 1 60
    ${IfNot} ${FileExists} "$INSTDIR\setup.switch"
      Return
    ${EndIf}
    ${If} ${FileExists} "$INSTDIR\setup.switch\*.*"
      ${ExitFor}  ; a folder: waiting does not change that
    ${EndIf}
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\setup.switch", i 0x40000000, i 0, p 0, i 3, i 0x04200000, p 0) p .r9'
    ${If} $9 != -1
      System::Call 'kernel32::CloseHandle(p r9)'  ; it was left by a computer that was switched off, and goes now
    ${EndIf}
    Sleep 500
  ${Next}
  Call ${UN}UnlockFolder
  StrCpy $Lock -1
  StrCpy $Held "setup.switch"
FunctionEnd

Function ${UN}UnlockFolder
  System::Call 'kernel32::CloseHandle(p $Lock)'
FunctionEnd
!macroend
!insertmacro Common ""
!insertmacro Common "un."
