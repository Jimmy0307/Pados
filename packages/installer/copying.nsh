; SPDX-License-Identifier: AGPL-3.0-only
; Where the setup copies the new version to, and whether there is room for it.
!define RESERVE_MB 200  ; what Windows and other programs write meanwhile; uninstall.exe and the entries
Var SpaceNeeded  ; MB, for the message
Var SpaceFree
Var SpaceWhere

; Another program uses the folder that an earlier run of this setup left. It stays as it is and is named at the end, like all old folders.
Function FreshName
  System::Call 'kernel32::GetTickCount() i .R0'
  ${Do}
    IntFmt $NewName "new-%08x" $R0
    ${IfNot} ${FileExists} "$INSTDIR\$NewName"
      ${ExitDo}
    ${EndIf}
    IntOp $R0 $R0 + 1
  ${Loop}
FunctionEnd

; A file that is open can be written, and then its folder cannot be moved. One that is only in the memory of a program is found by the copying.
Function LookAtNew
  ${IfNot} ${FileExists} "$INSTDIR\$NewName\*.*"
    Return
  ${EndIf}
  ClearErrors
  ExecWait '${LAUNCH} unused $NewName' $R9
  ${If} ${Errors}
  ${OrIf} $R9 != "0"
    Call ReadReport
    Call FreshName
  ${EndIf}
FunctionEnd

; $R0 = a folder, there or not -> $R1 = how many MB this account can still write there, or "" when Windows does not say; $R2 = its disk
Function FreeSpace
  StrCpy $R1 ""
  StrCpy $R2 $R0
  ${DoUntil} ${FileExists} "$R0\*.*"
    ${GetParent} "$R0" $R3
    ${If} $R3 == ""
    ${OrIf} $R3 == $R0
      Return
    ${EndIf}
    StrCpy $R0 $R3
  ${Loop}
  StrCpy $R4 "$R0\"
  System::Call 'kernel32::GetVolumePathNameW(w R4, w .R3, i ${NSIS_MAX_STRLEN}) i .R5'
  ${If} $R5 != 0
    StrCpy $R2 $R3
  ${EndIf}
  System::Call 'kernel32::GetDiskFreeSpaceExW(w R4, *l .R3, p 0, p 0) i .R5'
  ${If} $R5 != 0
    System::Int64Op $R3 / 1048576
    Pop $R1
  ${EndIf}
  !ifdef FAST  ; only a setup that was made for tests
    ReadEnvStr $R3 PADOS_TEST_FREE_MB
    ${If} $R3 != ""
      StrCpy $R1 $R3
    ${EndIf}
  !endif
FunctionEnd

; Refuses when $SpaceNeeded + the reserve is more than $R1, the free space of the folder $R0.
Function RefuseFull
  IntOp $SpaceNeeded $SpaceNeeded + ${RESERVE_MB}
  ${If} $R1 != ""
  ${AndIf} $R1 L< $SpaceNeeded  ; 64 bits: a share can have more MB than 32 hold
    StrCpy $SpaceFree $R1
    !insertmacro Refuse "$(TextNoSpace)"
  ${EndIf}
FunctionEnd

; Before the first change. A write that fails on a full disk ends the setup without a word of ours in the log. The new version lies beside the
; version before until it takes its place, and the setup unpacks everything into a file in %TEMP% first (SetCompressor /SOLID).
Function CheckSpace
  StrCpy $R0 $TEMP
  Call FreeSpace
  StrCpy $R6 $R1
  StrCpy $R7 $R2
  StrCpy $R0 $INSTDIR
  Call FreeSpace
  StrCpy $SpaceNeeded ${NEEDED_MB}
  StrCpy $SpaceWhere $INSTDIR
  ${If} $R2 == $R7
    IntOp $SpaceNeeded $SpaceNeeded + ${NEEDED_MB}
    Call RefuseFull
    Return
  ${EndIf}
  Call RefuseFull
  StrCpy $R1 $R6
  StrCpy $SpaceNeeded ${NEEDED_MB}
  StrCpy $SpaceWhere $TEMP
  Call RefuseFull
FunctionEnd
