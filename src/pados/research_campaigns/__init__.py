# SPDX-License-Identifier: AGPL-3.0-only
"""Research campaigns: a question that a person works on step by step, within limits set beforehand.

A campaign needs no table of its own:

* the goal holds the question, the inclusion criteria (its constraints) and the last day (its due date);
* one task of that goal, of the kind ``RESEARCH_REPORT``, holds the dossier: hypotheses, sources, evidence with the
  person's judgements, and the discussion. Every change of it is in the goal's history;
* every step is an ordinary work request with its own approval, noted in the goal's history.

``rules`` decides which step may be asked for (pure). ``service`` reads and writes. The kinds of work are referred to by
id only; the research pack brings them.
"""
