; SPDX-License-Identifier: AGPL-3.0-only
; What the uninstaller says about the data, and how the last files go.
Var HadData
Var DataState
Var DataSays
Var OwnStart
Var HomeThere
Var DataLeft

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

; $R1 = "part", "all" or "" (no value), in the entry of the list of programs: the program that could tell it goes next. Only in the entry of this
; very folder. It is on the disk when this returns.
Function un.WriteDataState
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 == $INSTDIR
    ${If} $R1 == ""
      DeleteRegValue HKCU "${UNINSTALL_KEY}\$AppId" "DataDeleted"
    ${Else}
      WriteRegStr HKCU "${UNINSTALL_KEY}\$AppId" "DataDeleted" $R1
    ${EndIf}
    System::Call 'advapi32::RegFlushKey(p 0x80000001) i .R0'  ; HKEY_CURRENT_USER
  ${EndIf}
  ClearErrors
FunctionEnd

; PADOS deletes config\pados.env before anything else of the data, and does not start with the data without it. So this file says whether
; a deletion has begun, also when it was killed. $DataState = "all" or "part" was deleted, by this or by an earlier uninstallation, or "".
; $HadData = "yes", "begun" (a first setup that did not finish) or "no".
Function un.ReadDataState
  Call un.HomeInR1
  StrCpy $DataState ""
  StrCpy $HadData "no"
  ReadRegStr $R0 HKCU "${UNINSTALL_KEY}\$AppId" "InstallLocation"
  ${If} $R0 == $INSTDIR
    ReadRegStr $DataState HKCU "${UNINSTALL_KEY}\$AppId" "DataDeleted"
  ${EndIf}
  ${If} ${FileExists} "$R1\config\pados.env"
    StrCpy $HadData "yes"
    ${If} $DataState != ""  ; there is data again
      StrCpy $DataState ""
      StrCpy $R1 ""
      Call un.WriteDataState
    ${EndIf}
  ${ElseIf} $DataState != ""
    StrCpy $HadData "yes"
  ${ElseIf} ${FileExists} "$R1\pados-home.json"
    StrCpy $HadData "begun"
  ${EndIf}
  ClearErrors
FunctionEnd

; $HomeThere = "yes": the data folder is there before delete-data runs. What was not there cannot have been deleted by it.
; Before delete-data: whoever comes after a run that ended in the middle finds "part". Nobody reads it while pados.env is there.
Function un.NoteBefore
  Call un.HomeInR1
  StrCpy $HomeThere "no"
  ${If} ${FileExists} "$R1\*.*"
    StrCpy $HomeThere "yes"
  ${EndIf}
  ${If} $HadData == "yes"
  ${AndIf} $DataState == ""
    StrCpy $R1 "part"
    Call un.WriteDataState
  ${EndIf}
FunctionEnd

; After delete-data answered $R9.
Function un.NoteDeletion
  Call un.HomeInR1
  ${If} ${FileExists} "$R1\config\pados.env"
    StrCpy $R1 ""
    Call un.WriteDataState
    Return
  ${EndIf}
  ${If} $R9 == "0"
  ${OrIf} $R9 == "7"
  ${AndIf} $HadData != "no"
  ${AndIf} $HomeThere == "yes"
    StrCpy $DataState "all"
  ${ElseIf} $HadData == "yes"
  ${AndIf} $DataState == ""
    StrCpy $DataState "part"
  ${EndIf}
  ${If} $DataState != ""
    StrCpy $R1 $DataState
    Call un.WriteDataState
  ${EndIf}
FunctionEnd

; $DataSays = what is true about the data when nothing more is deleted. Changes $R1: the data folder.
Function un.SayData
  Call un.HomeInR1
  StrCpy $DataSays "$(TextDataSafe)"
  ${If} $DataState == "all"
    StrCpy $DataSays "$(TextDataGone)"
  ${ElseIf} $DataState == "part"
    ${If} ${FileExists} "$R1\*.*"
      StrCpy $DataSays "$(TextDataRest)"
    ${Else}
      StrCpy $DataSays "$(TextDataRestAway)"
    ${EndIf}
  ${ElseIf} $HadData == "no"
    StrCpy $DataSays "$(TextDataNothing)"
  ${EndIf}
FunctionEnd

; PADOS could not be stopped, or not all of its data could be deleted: the program stays, so that it can be tried again.
Function un.RefuseStopped
  Call un.HomeInR1
  ${If} $DataState == "part"
    !insertmacro Refuse "$(TextDataPart)"
  ${EndIf}
  ${If} $DataState == "all"
    Call un.SayData
    !insertmacro Refuse "$(TextRunsYet)"
  ${EndIf}
  ${If} $R9 == "9"
    !insertmacro Refuse "$(TextDataInUse)"
  ${EndIf}
  !insertmacro Refuse "$(TextNotRemoved)"
FunctionEnd

; $DataLeft = the names in the data folder $R1, at most 10, without the mark of PADOS.
Function un.ListLeft
  StrCpy $DataLeft ""
  StrCpy $R8 0
  FindFirst $R2 $R3 "$R1\*.*"
  ${DoWhile} $R3 != ""
    ${If} $R3 != "."
    ${AndIf} $R3 != ".."
    ${AndIf} $R3 != "pados-home.json"
      IntOp $R8 $R8 + 1
      ${If} $R8 > 10
        StrCpy $DataLeft "$DataLeft$\r$\n..."
        ${ExitDo}
      ${EndIf}
      StrLen $R4 $R3
      ${If} $R4 > 40  ; a text of NSIS has 1023 characters at most: with long names its end would be missing
        StrCpy $R3 $R3 37
        StrCpy $R3 "$R3..."
      ${EndIf}
      StrCpy $DataLeft "$DataLeft$\r$\n$R3"
    ${EndIf}
    FindNext $R2 $R3
  ${Loop}
  FindClose $R2
  ClearErrors
FunctionEnd

; After "stop" and after "delete-data": ends here when PADOS did not stop, or something still runs.
Function un.CheckRuns
  ${If} $R9 == "4"
  ${OrIf} $R9 == "9"  ; a file of the data is in use, and nothing was deleted
    Call un.RefuseStopped
  ${EndIf}
  Call un.LookForPrograms
  ${If} $Answer == "unknown"
  ${AndIf} $R9 != "0"
  ${AndIf} $R9 != "3"
  ${AndIf} $R9 != "5"
  ${AndIf} $R9 != "6"
  ${AndIf} $R9 != "7"
  ${AndIf} $R9 != "8"
    StrCpy $Answer "yes"
  ${EndIf}
  ${If} $Answer == "yes"
    Call un.RefuseStopped
  ${EndIf}
FunctionEnd

; What to do with the answer $R9 of delete-data: go on, or go on and say that the data is kept ($Kept), or end here.
Function un.CheckData
  Call un.HomeInR1
  ${If} $DataState == "part"
    Call un.CheckPart
    Return
  ${EndIf}
  StrCpy $DataLeft ""
  ${If} $R9 == "7"
  ${OrIf} $DataState == "all"  ; now, or by an earlier run whose program could not go: then PADOS cannot answer any more
    Call un.ListLeft
  ${EndIf}
  ${If} $DataLeft != ""
    StrCpy $Kept "yes"
    ${If} $R9 != "7"  ; somebody can have put new files there since, PADOS too
      !insertmacro Tell "$(TextDataThere)" MB_ICONINFORMATION
      Return
    ${EndIf}
    !insertmacro Tell "$(TextDataLeft)" MB_ICONINFORMATION
    Return
  ${EndIf}
  ${If} $DeleteData = 0
  ${OrIf} $DataState == "all"
  ${OrIf} $R9 == "8"  ; PADOS never ran here: no folder, and nothing of it in Windows
    Return
  ${EndIf}
  ${GetParent} "$R1" $R2
  ${If} $R9 == "5"  ; PADOS could not reach the folder. A damaged PADOS did not look
  ${OrIfNot} ${FileExists} "$R2\*.*"
    StrCpy $Kept "yes"
    !insertmacro Tell "$(TextDataAway)" MB_ICONEXCLAMATION
  ${ElseIfNot} ${FileExists} "$R1\*.*"
    StrCpy $Kept "yes"  ; the passwords and keys that Windows keeps, at least
    !insertmacro Tell "$(TextDataNotFound)" MB_ICONINFORMATION
  ${ElseIf} $R9 == "0"
  ${AndIf} $HadData == "no"
    !insertmacro Tell "$(TextDataEmpty)" MB_ICONINFORMATION
  ${ElseIf} $R9 == "3"
    StrCpy $Kept "yes"
    !insertmacro Tell "$(TextDataShared)" MB_ICONINFORMATION
  ${ElseIf} $R9 != "0"
  ${OrIf} ${FileExists} "$R1\config\pados.env"
    StrCpy $Kept "yes"  ; a damaged program deletes nothing
    !insertmacro Tell "$(TextDataKept)" MB_ICONEXCLAMATION
  ${EndIf}
FunctionEnd

; A part of the data was deleted, now or before. Another try can help, except when PADOS is damaged (40), may not delete the rest (3),
; cannot reach it (5) or does not find it (6): then the program goes, or nobody could ever remove it with this choice.
Function un.RefusePart
  ${If} $DataState == "part"
  ${AndIf} $R9 != "40"
  ${AndIf} $R9 != "3"
  ${AndIf} $R9 != "5"
  ${AndIf} $R9 != "6"
  ${AndIf} $HomeThere == "yes"
    Call un.RefuseStopped
  ${EndIf}
FunctionEnd

Function un.CheckPart
  ${If} $DeleteData = 1
    StrCpy $Kept "yes"
  ${EndIf}
  Call un.SayData
  !insertmacro Tell "$DataSays" MB_ICONEXCLAMATION
FunctionEnd

; A part of the program stays: $Damaged. Not one word about the data that is not true.
Function un.RefuseLeft
  Call un.SayData
  ${If} $Damaged == "$PLUGINSDIR\PADOS.exe"
    !insertmacro Refuse "$(TextHelperLeft)"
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

; Before the first file goes, of the program or of the data: when another program uses one, nothing of the program is removed (launcher/free.c). What is taken after this
; look is tried again for as long. $R9 stays as it is when this returns.
Function un.LookForUsed
  Push $R9
  ClearErrors
  ExecWait '${LAUNCH} unused' $R9
  ${IfNot} ${Errors}
  ${AndIf} $R9 == "0"
    Pop $R9
    Return
  ${EndIf}
  Call un.ReadFailure
  ${If} $R4 != "FILE_IN_USE$\r$\n"  ; the code, from ReadReport
    Call un.RefuseLeft
  ${EndIf}
  Call un.SayData
  !insertmacro Refuse "$(TextProgramInUse)"
FunctionEnd

; Below a folder "Startup" the user can have an entry with this name that starts something else: it stays. $OwnStart = "yes": it starts this
; very program, "unknown": it could not be read. IShellLinkW::GetPath, through IPersistFile::Load.
Function un.FindStart
  StrCpy $OwnStart "no"
  StrCpy $3 ""
  ${IfNot} ${FileExists} "$SMSTARTUP\$AppId.lnk"
    Return
  ${EndIf}
  StrCpy $OwnStart "unknown"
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
  ${If} $3 == ""
    Return
  ${EndIf}
  StrCpy $OwnStart "no"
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
  ${If} $OwnStart == "unknown"
    !insertmacro Tell "$(TextStartStays)" MB_ICONINFORMATION
  ${EndIf}
  ${If} $OwnStart != "yes"
    Return
  ${EndIf}
  ${For} $R8 1 ${TRIES}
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
  ${For} $R8 1 ${TRIES}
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
  ${For} $R8 1 ${TRIES}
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
  ${For} $R8 1 ${TRIES}
    StrCpy $Damaged ""
    !insertmacro NameLeft "install.txt"
    !insertmacro NameLeft "setup.lock"
    ${If} $Damaged == ""
      ${ExitFor}
    ${EndIf}
    Sleep 500
  ${Next}
FunctionEnd
