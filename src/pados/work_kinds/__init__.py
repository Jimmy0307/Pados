# SPDX-License-Identifier: AGPL-3.0-only
"""The kinds of work a person can ask for from the web, as one registry.

A kind is a frozen ``contract.WorkKind``: its names, its typed inputs (the web form is drawn from them), its typed
outputs and, for a deterministic kind, the pure function that does the work. To add one, put a module named
``work_kinds.py`` with ``WORK_KINDS = (WorkKind(...), ...)`` in a package two levels below ``pados`` (for example a
capability pack). ``registry`` finds it; no core file names the pack. See docs/product/WORK_KINDS.md.

A kind grants nothing. Every run still goes plan -> approval -> governed loop step -> receipt -> result candidate.
"""
