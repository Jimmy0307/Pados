; SPDX-License-Identifier: AGPL-3.0-only

; $R0 = the first thing in $INSTDIR that no setup or uninstaller of PADOS left there, or "". An uninstaller that waits cannot delete
; itself, and a setup that failed keeps its copy: neither may stand in the way of the next installation.
!macro KnowOldFile NAME
  ${If} $R2 == "${NAME}.old"
    StrCpy $R3 "ours"
  ${EndIf}
!macroend
Function LookForForeignFiles
  StrCpy $R0 ""
  FindFirst $R1 $R2 "$INSTDIR\*.*"
  ${DoWhile} $R2 != ""
    StrCpy $R3 $R2 4
    ${If} $R3 == "old-"  ; what could not be deleted after an upgrade
      StrCpy $R3 "new-"
    ${EndIf}
    StrLen $R4 $R2
    ${If} $R2 == "."
    ${OrIf} $R2 == ".."
    ${OrIf} $R2 == "uninstall.exe"
    ${OrIf} $R2 == "pados-start.log"
    ${OrIf} $R2 == "node.old"  ; an old folder that could not be deleted completely
    ${OrIf} $R2 == "cli.old"
    ${OrIf} $R2 == "package.old"
    ${OrIf} $R2 == "postgres.old"
    ${OrIf} $R2 == "install.txt.new"
    ${OrIf} $R2 == "setup.switch"
    ${OrIf} $R2 == "setup.lock"  ; it goes when the last program that looks at it closes it, for example a virus scanner
      StrCpy $R3 "ours"
    ${ElseIf} $R3 == "new-"
    ${AndIf} $R4 = 12
    ${AndIf} ${FileExists} "$INSTDIR\$R2\*.*"
      StrCpy $R3 "ours"
    ${EndIf}
    ${IfNot} ${FileExists} "$INSTDIR\$R2\*.*"
      !insertmacro EachFile KnowOldFile  ; a file that could not be deleted after an upgrade
    ${EndIf}
    ${If} $R3 != "ours"
      StrCpy $R0 $R2
      ${ExitDo}
    ${EndIf}
    FindNext $R1 $R2
  ${Loop}
  FindClose $R1
FunctionEnd

; Folders of earlier setups that nothing uses any more: an unfinished copy (new-xxxxxxxx), or what could not be deleted after an upgrade
; (old-xxxxxxxx, node.old and so on). Neither the setup nor the uninstaller deletes them. $Leftovers = one line for each, with its size, or "".
!macro LookForLeftovers UN
Function ${UN}LookForLeftovers
  StrCpy $Leftovers ""
  ${If} ${FileExists} "$INSTDIR\setup.pending"  ; then cli.old and the others are the version before, which comes back from there
    Return
  ${EndIf}
  FindFirst $R1 $R2 "$INSTDIR\*.*"
  ${DoWhile} $R2 != ""
    StrCpy $R3 $R2 4
    StrLen $R5 $R2
    ${If} $R3 == "old-"
      StrCpy $R3 "new-"
    ${EndIf}
    ${If} $R3 == "new-"
    ${AndIf} $R5 = 12
      StrCpy $R4 "ours"
    ${ElseIf} $R2 == "node.old"
    ${OrIf} $R2 == "cli.old"
    ${OrIf} $R2 == "package.old"
    ${OrIf} $R2 == "postgres.old"
      StrCpy $R4 "ours"
    ${Else}
      StrCpy $R4 ""
    ${EndIf}
    ${If} $R4 == "ours"
    ${AndIf} ${FileExists} "$INSTDIR\$R2\*.*"
      ${GetSize} "$INSTDIR\$R2" "/S=0M" $R3 $R4 $R5
      StrCpy $Leftovers "$Leftovers$\r$\n$INSTDIR\$R2 ($R3 MB)"
    ${EndIf}
    FindNext $R1 $R2
  ${Loop}
  FindClose $R1
FunctionEnd
!macroend

; Only the entries that WriteShortcuts makes, in both languages; the folder may have some that the user made.
!macro DeleteShortcut NAME
  Delete "$SMPROGRAMS\$AppId\${NAME}.lnk"
!macroend
!macro DeleteShortcuts
  !insertmacro DeleteShortcut "PADOS"
  !insertmacro BothLanguages DeleteShortcut
!macroend
!macro NameLeftShortcut NAME
  ${If} ${FileExists} "$SMPROGRAMS\$AppId\${NAME}.lnk"
    StrCpy $Damaged "$SMPROGRAMS\$AppId\${NAME}.lnk"
  ${EndIf}
!macroend
!macro NameLeftShortcuts
  !insertmacro NameLeftShortcut "PADOS"
  !insertmacro BothLanguages NameLeftShortcut
!macroend
