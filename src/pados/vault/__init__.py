# SPDX-License-Identifier: AGPL-3.0-only
"""Obsidian: a readable copy of a project in Markdown, and the way back for edits, as proposals (ADR-013).

PostgreSQL stays the authority. The copy (``notes``, ``snapshot``) goes into the folder the operator configured
(``folder``) or into a ZIP (``archive``). A file PADOS did not write, and a file a person changed, is never
overwritten or deleted. An edit changes nothing in PADOS: ``proposals`` shows it and, when the person says so, turns it
into a candidate memory, a proposed decision or a work request, which the existing gates then decide.
"""
