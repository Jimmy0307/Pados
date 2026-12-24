; SPDX-License-Identifier: AGPL-3.0-only
; Programs and libraries beside PADOS.exe that are not of PADOS. The start programs refuse to work with them (launcher/strays.c), so
; the setup gives them another name; it deletes nothing that it did not make. The folders need no such look: they are replaced whole.

!macro StraysAside KIND
  FindFirst $R0 $R1 "$INSTDIR\*.${KIND}"
  ${DoWhile} $R1 != ""
    ${If} $R1 != "PADOS.exe"
    ${AndIf} $R1 != "pados-run.exe"
    ${AndIf} $R1 != "uninstall.exe"
      Rename "$INSTDIR\$R1" "$INSTDIR\$R1.not-of-pados"
    ${EndIf}
    FindNext $R0 $R1
  ${Loop}
  FindClose $R0
!macroend

Function SetStraysAside
  !insertmacro StraysAside "dll"
  !insertmacro StraysAside "exe"
  !insertmacro StraysAside "pyd"
  !insertmacro StraysAside "node"
  ClearErrors
FunctionEnd

; $R0 = the first thing in $INSTDIR that no setup or uninstaller of PADOS left there, or "". An uninstaller that waits cannot delete
; itself, and a setup that failed keeps its copy: neither may stand in the way of the next installation.
Function LookForForeignFiles
  StrCpy $R0 ""
  FindFirst $R1 $R2 "$INSTDIR\*.*"
  ${DoWhile} $R2 != ""
    StrCpy $R3 $R2 4
    StrLen $R4 $R2
    ${If} $R2 == "."
    ${OrIf} $R2 == ".."
    ${OrIf} $R2 == "uninstall.exe"
    ${OrIf} $R2 == "pados-start.log"
      StrCpy $R3 "ours"
    ${ElseIf} $R3 == "new-"
    ${AndIf} $R4 = 12
    ${AndIf} ${FileExists} "$INSTDIR\$R2\*.*"
      StrCpy $R3 "ours"
    ${EndIf}
    ${If} $R3 != "ours"
      StrCpy $R0 $R2
      ${ExitDo}
    ${EndIf}
    FindNext $R1 $R2
  ${Loop}
  FindClose $R1
FunctionEnd
