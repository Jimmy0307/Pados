# SPDX-License-Identifier: AGPL-3.0-only
"""Unattended development runs over one approved plan.

A person approves a plan (goal, tasks, writable paths, checks). The factory then works through it alone. Agents have no
tools: they ask for files and propose edits as text, and the factory turns the edits into a Git tree. That one tree is
exported once for the plan's checks, which run in an operating-system sandbox, and once more for a reviewer from a
different provider, and it is exactly what is committed to the run's own branch. Failures are repaired a bounded number
of times. Whatever needs judgement becomes a
Decision Request. The factory never merges, pushes, or decides one of its own requests, and its records grant no
authority in PADOS Core. See ``docs/development/DEVELOPMENT_FACTORY.md``.
"""
