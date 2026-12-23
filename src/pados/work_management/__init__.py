# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's daily work loop: goals, tasks, plans, runs, decisions and recovery for the Control Center.

PADOS has several records called goal, task or plan. This is the authority for each, and what this package adds:

=====================  ==================================================  ============================================
Question               Authority                                           Written by
=====================  ==================================================  ============================================
What do I want?        ``project_goals`` (P6.11), versioned                ``goals`` through ``ProjectGoalService``
What happened to it?   ``project_goal_events`` (append-only)               every mutation here
Which tasks, now?      ``project_task_drafts`` (20261223_0024)             ``tasks``; text only, no execution state
When, who, what first? planning columns, ``project_milestones``,           ``tasks``, ``planning``, ``links``; never a
                       ``project_goal_schedules``,                         state of a task
                       ``project_item_links`` (20261224_0025)
What was approved?     ``project_plans`` snapshot + WORK_ROUTE approval    ``plans`` through ``ProjectPlanService``
What is running?       ``task_goals``/``task_plans``/``task_loops``        the TaskLoop (P6.10), unchanged
Is a result accepted?  ``result_acceptance_decisions``                     the Remote console, with WebAuthn step-up
=====================  ==================================================  ============================================

``project_tasks`` (P6.11) stays what it was: tasks of the project controller under an approved plan. ``tasks``
(the first schema) and ``cognitive_work_items`` (the graph workspace) are not part of the product work loop.

Nothing here routes, executes or accepts work. A state that comes from execution is read from the TaskLoop each time
and never stored on a task, so editing a task can not change it.
"""
