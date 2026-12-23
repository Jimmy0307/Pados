# SPDX-License-Identifier: AGPL-3.0-only
"""Scheduled work: at a time, or when a document gets a new version, ask a person for the same work again.

``rules``    when a schedule is due (pure; time zones, daylight saving time, missed times).
``store``    what a person sets up, pauses, resumes and deletes, and the pages that show it.
``firing``   one look of the server: settle what was asked, then ask for what is due now.
``runner``   the thread that looks every few seconds while the server runs.

A schedule has no authority. An approval is for one request, so every firing creates a new request and asks for its
own WORK_ROUTE approval. The only thing the server does by itself is what the person just approved: start that request.
"""
