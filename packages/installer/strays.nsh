; SPDX-License-Identifier: AGPL-3.0-only

; $R0 = the first thing in $INSTDIR that no setup or uninstaller of PADOS left there, or "". An uninstaller that waits cannot delete
; itself, and a setup that failed keeps its copy: neither may stand in the way of the next installation.
!macro KnowOldFile NAME
  ${If} $R2 == "${NAME}.old"
    StrCpy $R3 "ours"
  ${EndIf}
!macroend
; $Owner = "PADOS" when uninstall.exe is one of PADOS: every one of them says so in its version information. Many products have a file of
; this name. One that goes at this moment (its uninstaller has just ended) is no obstacle either.
Var Owner
Function WhoseUninstaller
  StrCpy $Owner "PADOS"
  ${For} $0 1 10  ; a virus scanner can hold it for a moment
    ${IfNot} ${FileExists} "$INSTDIR\uninstall.exe"
      Return
    ${EndIf}
    System::Call '$SYSDIR\version.dll::GetFileVersionInfoSizeW(w "$INSTDIR\uninstall.exe", p 0) i .r1'
    ${If} $1 <> 0
      ${ExitFor}
    ${EndIf}
    Sleep 300
  ${Next}
  StrCpy $Owner ""
  ${If} $1 = 0
    Return
  ${EndIf}
  System::Alloc $1
  Pop $2
  System::Call '$SYSDIR\version.dll::GetFileVersionInfoW(w "$INSTDIR\uninstall.exe", i 0, i r1, p r2) i .r0'
  ${If} $0 <> 0
    System::Call '$SYSDIR\version.dll::VerQueryValueW(p r2, w "\StringFileInfo\040904b0\ProductName", *p .r3, *i .r4) i .r0'
    ${If} $0 <> 0
    ${AndIf} $4 > 0
      System::Call 'kernel32::lstrcpynW(w .s, p r3, i 64) p'
      Pop $Owner
    ${EndIf}
  ${EndIf}
  System::Free $2
FunctionEnd

; $R0 = "yes" when a list of files or a complete record of PADOS is in $INSTDIR. Other products have an install.txt, too.
Function KnowPados
  StrCpy $R0 "complete"
  Call ReadRecord
  StrCpy $R0 $R1
  ${If} ${FileExists} "$INSTDIR\pados-files.txt"
    StrCpy $R0 "yes"
  ${EndIf}
FunctionEnd

Function LookForForeignFiles
  Call WhoseUninstaller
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
    ${OrIf} $R2 == "pados-start.log"
    ${OrIf} $R2 == "node.old"  ; an old folder that could not be deleted completely
    ${OrIf} $R2 == "cli.old"
    ${OrIf} $R2 == "package.old"
    ${OrIf} $R2 == "postgres.old"
    ${OrIf} $R2 == "install.txt.new"
    ${OrIf} $R2 == "setup.switch"
    ${OrIf} $R2 == "setup.lock"  ; it goes when the last program that looks at it closes it, for example a virus scanner
      StrCpy $R3 "ours"
    ${ElseIf} $R2 == "uninstall.exe"
      ${If} $Owner == "PADOS"
        StrCpy $R3 "ours"
      ${EndIf}
    ${ElseIf} $R2 == "install.txt"  ; one that is cut, beside the uninstaller
      ${If} $Owner == "PADOS"
      ${AndIf} ${FileExists} "$INSTDIR\uninstall.exe"
        StrCpy $R3 "ours"
      ${EndIf}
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

; ---- entries of the Start menu and of the folder "Startup" ----
; The user can have one with the name of ours that starts something else. Such an entry is neither deleted nor written over.
Var LinkFile
Var LinkOwner
Var LinksKept  ; one line for each
Var OldPlace  ; where Windows says that the installation is, before this setup writes there

; Whose entry is $LinkFile? $LinkOwner = "" (it is not there), "ours" (it starts a program of $INSTDIR), "gone" (one of a PADOS that is not
; there any more), "other", "busy" (another program holds it) or "unknown" (not readable). IShellLinkW::GetPath, through IPersistFile::Load.
!macro WhoseLink UN
Function ${UN}WhoseLink
  StrCpy $LinkOwner ""
  ${IfNot} ${FileExists} "$LinkFile"
    Return
  ${EndIf}
  StrCpy $LinkOwner "unknown"
  StrCpy $3 ""
  System::Call 'ole32::CoCreateInstance(g "{00021401-0000-0000-C000-000000000046}", p 0, i 1, g "{000214F9-0000-0000-C000-000000000046}", *p .r1) i .r0'
  ${If} $0 = 0
    System::Call '$1->0(g "{0000010b-0000-0000-C000-000000000046}", *p .r2) i .r0'
    ${If} $0 = 0
      System::Call '$2->5(w "$LinkFile", i 0) i .r0'
      ${If} $0 = 0
        System::Call '$1->3(w .r3, i ${NSIS_MAX_STRLEN}, p 0, i 0) i .r0'
      ${ElseIf} $0 = 0x80070020  ; ERROR_SHARING_VIOLATION
      ${OrIf} $0 = 0x80030020  ; STG_E_SHAREVIOLATION
        StrCpy $LinkOwner "busy"
      ${EndIf}
      System::Call '$2->2()'
    ${EndIf}
    System::Call '$1->2()'
  ${EndIf}
  ${If} $3 == ""
    Return
  ${EndIf}
  StrCpy $LinkOwner "other"
  ${GetFileName} "$3" $5
  ${IfNot} ${FileExists} "$3"
    ${If} $5 == "PADOS.exe"
    ${OrIf} $5 == "PADOS Terminal.cmd"
    ${OrIf} $5 == "Set up AI.cmd"
      StrCpy $LinkOwner "gone"
    ${ElseIf} $5 == "uninstall.exe"  ; many products have one, so its place must be the one of PADOS
      ${GetParent} "$3" $5
      ${If} $OldPlace != ""
      ${AndIf} $5 == $OldPlace
        StrCpy $LinkOwner "gone"
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ${GetParent} "$3" $3  ; the folder is still there when the uninstaller has deleted the program itself
  StrCpy $4 "$INSTDIR"
  System::Call 'kernel32::GetLongPathNameW(w r3, w .r5, i ${NSIS_MAX_STRLEN}) i .r0'  ; one of the two can be written with short names
  ${If} $0 <> 0
    StrCpy $3 $5
  ${EndIf}
  System::Call 'kernel32::GetLongPathNameW(w r4, w .r5, i ${NSIS_MAX_STRLEN}) i .r0'
  ${If} $0 <> 0
    StrCpy $4 $5
  ${EndIf}
  ${If} $3 == $4
    StrCpy $LinkOwner "ours"
  ${EndIf}
FunctionEnd

Function ${UN}DeleteOurLink
  Call ${UN}WhoseLink
  ${If} $LinkOwner == "ours"
  ${OrIf} $LinkOwner == "gone"
    Delete "$LinkFile"
  ${EndIf}
FunctionEnd
!macroend

; Only the entries that WriteShortcuts makes, in both languages; the folder may have some that the user made.
!macro DeleteShortcut NAME
  StrCpy $LinkFile "$SMPROGRAMS\$AppId\${NAME}.lnk"
  Call DeleteOurLink
!macroend
!macro un.DeleteShortcut NAME
  StrCpy $LinkFile "$SMPROGRAMS\$AppId\${NAME}.lnk"
  Call un.DeleteOurLink
!macroend
!macro DeleteShortcuts UN
  !insertmacro ${UN}DeleteShortcut "PADOS"
  !insertmacro BothLanguages ${UN}DeleteShortcut
!macroend

; After DeleteOurLink: what is still there is not ours, or it is held, and then it is written over.
!macro WriteLink FILE PROGRAM WORDS ICON
  StrCpy $LinkFile "${FILE}"
  Call WhoseLink
  ${If} $LinkOwner == ""
  ${OrIf} $LinkOwner == "ours"
  ${OrIf} $LinkOwner == "gone"
    CreateShortcut "$LinkFile" "${PROGRAM}" "${WORDS}" "${ICON}"
  ${Else}
    StrCpy $LinksKept "$LinksKept$\r$\n$LinkFile"
  ${EndIf}
!macroend

!macro NameLeftShortcut NAME
  StrCpy $LinkFile "$SMPROGRAMS\$AppId\${NAME}.lnk"
  Call un.WhoseLink
  ${If} $LinkOwner == "ours"
  ${OrIf} $LinkOwner == "gone"
  ${OrIf} $LinkOwner == "busy"
    StrCpy $Damaged "$LinkFile"
  ${EndIf}
!macroend
!macro NameLeftShortcuts
  !insertmacro NameLeftShortcut "PADOS"
  !insertmacro BothLanguages NameLeftShortcut
!macroend
