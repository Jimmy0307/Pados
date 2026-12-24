/* SPDX-License-Identifier: AGPL-3.0-only */
/* The DLL that the stand-in for python.exe and node.exe imports, as Python imports python312.dll. */
__declspec(dllexport) int part(void) {
    return 7;
}
