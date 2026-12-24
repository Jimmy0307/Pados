; SPDX-License-Identifier: AGPL-3.0-only
; What the uninstaller says about the data, and how the last files go.
Var HadData
Var DataState
Var DataSays
Var OwnStart

; A silent run shows nothing, so the log has every word.
!macro Tell TEXT ICON
  StrCpy $Reason "${TEXT}"
  Push $Reason
  Call un.WriteReason
  MessageBox MB_OK|${ICON} "$Reason" /SD IDOK
!macroend

Function un.HomeInR1
  StrCpy $R1 $DataHome
  ${If} $R1 == ""
    ReadEnvStr $R1 PADOS_HOME
  ${EndIf}
  ${If} $R1 == ""
    StrCpy $R1 "$LOCALAPPDATA\PADOS"
  ${EndIf}
FunctionEnd

; PADOS deletes config\pados.env before anything else of the data, and does not start with the data without it. So this file says whether
; a deletion has begun, also when it was killed. $DataState = "all" or "part" was deleted, by this or by an earlier uninstallation, or "".
; It is kept in the entry of the list of programs, for the program that could tell it goes next.
Function un.ReadDataState
  Call un.HomeInR1
  StrCpy $DataState ""
  StrCpy $HadData "yes"
  ${IfNot} ${FileExists} "$R1\config\pados.env"
    StrCpy $HadData "no"
    ReadRegStr $DataState HKCU "${UNINSTALL_KEY}\$AppId" "DataDeleted"
    ClearErrors
  ${EndIf}
FunctionEnd

; After delete-data answered $R9.
Function un.NoteDeletion
  Call un.HomeInR1
  ${If} ${FileExists} "$R1\config\pados.env"
    Return
  ${EndIf}
  ${If} $R9 == "0"
    StrCpy $DataState "all"
  ${ElseIf} $HadData == "yes"
    StrCpy $DataState "part"
  ${EndIf}
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 == $INSTDIR
  ${AndIf} $DataState != ""
    WriteRegStr HKCU "${UNINSTALL_KEY}\$AppId" "DataDeleted" $DataState
  ${EndIf}
  ClearErrors
FunctionEnd

; PADOS could not be stopped, or not all of its data could be deleted: the program stays, so that it can be tried again.
Function un.RefuseStopped
  Call un.HomeInR1
  ${If} $DataState == "part"
    !insertmacro Refuse "$(TextDataPart)"
  ${EndIf}
  !insertmacro Refuse "$(TextNotRemoved)"
FunctionEnd

; What to do with the answer $R9 of the program: go on, go on and say that the data is kept ($Kept), or end here.
Function un.CheckStopped
  ${If} $R9 == "4"
    Call un.RefuseStopped
  ${EndIf}
  Call un.LookForPrograms
  ${If} $Answer == "unknown"
  ${AndIf} $R9 != "0"
  ${AndIf} $R9 != "3"
    StrCpy $Answer "yes"
  ${EndIf}
  ${If} $Answer == "yes"
    Call un.RefuseStopped
  ${EndIf}
  Call un.HomeInR1
  ${If} $DataState == "part"
    ${If} $DeleteData = 1
      ${If} $R9 != "40"  ; not damaged: it can try again
        Call un.RefuseStopped
      ${EndIf}
      StrCpy $Kept "yes"
    ${EndIf}
    !insertmacro Tell "$(TextDataRest)" MB_ICONEXCLAMATION
    Return
  ${EndIf}
  ${If} $DeleteData = 0
  ${OrIf} $DataState == "all"
    Return
  ${EndIf}
  ${If} $R9 == "3"
    StrCpy $Kept "yes"
    !insertmacro Tell "$(TextDataShared)" MB_ICONINFORMATION
  ${ElseIf} ${FileExists} "$R1\*.*"
    StrCpy $Kept "yes"  ; a damaged program deletes nothing
    !insertmacro Tell "$(TextDataKept)" MB_ICONEXCLAMATION
  ${EndIf}
FunctionEnd

; A part of the program stays: $Damaged. Not one word about the data that is not true.
Function un.RefuseLeft
  Call un.HomeInR1
  StrCpy $DataSays "$(TextDataSafe)"
  ${If} $DataState == "all"
    StrCpy $DataSays "$(TextDataGone)"
  ${ElseIf} $DataState == "part"
    StrCpy $DataSays "$(TextDataRest)"
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\$Damaged\*.*"
  ${AndIf} $Damaged != "node"
  ${AndIf} $Damaged != "cli"
  ${AndIf} $Damaged != "package"
  ${AndIf} $Damaged != "postgres"
    !insertmacro Refuse "$(TextLeftFolder)"
  ${EndIf}
  !insertmacro Refuse "$(TextLeft)"
FunctionEnd

; Below a folder "Startup" the user can have an entry with this name that starts something else: it stays. $OwnStart = "yes": it starts this
; very program. IShellLinkW::GetPath, through IPersistFile::Load.
Function un.FindStart
  StrCpy $OwnStart "no"
  StrCpy $3 ""
  ${IfNot} ${FileExists} "$SMSTARTUP\$AppId.lnk"
    Return
  ${EndIf}
  System::Call 'ole32::CoCreateInstance(g "{00021401-0000-0000-C000-000000000046}", p 0, i 1, g "{000214F9-0000-0000-C000-000000000046}", *p .r1) i .r0'
  ${If} $0 = 0
    System::Call '$1->0(g "{0000010b-0000-0000-C000-000000000046}", *p .r2) i .r0'
    ${If} $0 = 0
      System::Call '$2->5(w "$SMSTARTUP\$AppId.lnk", i 0) i .r0'
      ${If} $0 = 0
        System::Call '$1->3(w .r3, i ${NSIS_MAX_STRLEN}, p 0, i 0) i .r0'
      ${EndIf}
      System::Call '$2->2()'
    ${EndIf}
    System::Call '$1->2()'
  ${EndIf}
  StrCpy $4 "$INSTDIR\PADOS.exe"
  System::Call 'kernel32::GetLongPathNameW(w r3, w .r5, i ${NSIS_MAX_STRLEN}) i .r0'  ; one of the two can be written with short names
  ${If} $0 <> 0
    StrCpy $3 $5
  ${EndIf}
  System::Call 'kernel32::GetLongPathNameW(w r4, w .r5, i ${NSIS_MAX_STRLEN}) i .r0'
  ${If} $0 <> 0
    StrCpy $4 $5
  ${EndIf}
  ${If} $3 == $4
    StrCpy $OwnStart "yes"
  ${EndIf}
FunctionEnd

; Only when everything else is gone. $Damaged = the entry when it stays.
Function un.RemoveStart
  ${If} $OwnStart != "yes"
    Return
  ${EndIf}
  ${For} $R8 1 20
    Delete "$SMSTARTUP\$AppId.lnk"
    ${IfNot} ${FileExists} "$SMSTARTUP\$AppId.lnk"
      Return
    ${EndIf}
    Sleep 500
  ${Next}
  StrCpy $Damaged "$SMSTARTUP\$AppId.lnk"
FunctionEnd

; install.txt and uninstall.exe go together or not at all: without the first the second does not start again. install.txt is open here, so
; nobody else can hold it, and it is marked: Windows deletes it when it is closed. $Damaged = the file that stays, or "".
Function un.RemoveLast
  StrCpy $Damaged "install.txt"
  SetFileAttributes "$INSTDIR\install.txt" NORMAL
  ${For} $R8 1 20
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\install.txt", i 0x10000, i 1, p 0, i 3, i 0x200000, p 0) p .r9'  ; DELETE
    ${If} $9 != -1
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
  ${If} $9 = -1
    Return
  ${EndIf}
  System::Call 'kernel32::SetFileInformationByHandle(p r9, i 4, *i 1, i 4) i .R0'  ; FileDispositionInfo
  ${If} $R0 != 0
    StrCpy $Damaged ""
    ${If} $EXEFILE != "uninstall.exe"  ; Windows started a copy of it. Started with _?= it runs from its own file, which must stay
      Call un.RemoveUninstaller
    ${EndIf}
    ${If} $Damaged != ""
      System::Call 'kernel32::SetFileInformationByHandle(p r9, i 4, *i 0, i 4)'
    ${EndIf}
  ${EndIf}
  System::Call 'kernel32::CloseHandle(p r9)'
FunctionEnd

Function un.RemoveUninstaller
  ${For} $R8 1 20
    StrCpy $Damaged ""
    Delete "$INSTDIR\uninstall.exe"
    !insertmacro NameLeft "uninstall.exe"
    ${If} $Damaged == ""
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
FunctionEnd

; What goes with its last handle can stay for a moment, when another program looks at it. $Damaged = the file that stays, or "".
Function un.WaitForLast
  ${For} $R8 1 20
    StrCpy $Damaged ""
    !insertmacro NameLeft "install.txt"
    !insertmacro NameLeft "setup.lock"
    ${If} $Damaged == ""
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
FunctionEnd
