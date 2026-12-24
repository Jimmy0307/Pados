; SPDX-License-Identifier: AGPL-3.0-only
; How the setup changes from the version before to the new one, and back: only by renaming complete folders on the same disk.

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
