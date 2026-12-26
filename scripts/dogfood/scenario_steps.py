# SPDX-License-Identifier: AGPL-3.0-only
"""The eight product scenarios as a table: which step of which live flow proves each step of a scenario.

``scenarios.py`` runs the flows and fills the table. Rules:

- a proof names the steps of a flow that must have passed. A step that is missing in the result of the flow is NOT_RUN, never passed;
- ``page`` names those of them that a real browser did on the installed pages. Without one the step has no proof of the page;
- ``simulated`` names every part that was not the real one. Such a step never counts as "real runtime";
- ``external`` says what only a second computer, a phone, a cloud account or GitHub can prove. That stays NOT_LIVE_VALIDATED here.
"""
from __future__ import annotations

from dataclasses import dataclass

from model_place import STEP as MODEL_PLACE

PERSON = "the person at the terminal (the script types the confirmation, or a fixture authorizes the model)"
KEY = "the security key (Chromium's or the script's software authenticator)"


@dataclass(frozen=True)
class Proof:
    flow: str
    steps: tuple[str, ...]
    page: tuple[str, ...] = ()
    simulated: tuple[str, ...] = ()


@dataclass(frozen=True)
class Step:
    scenario: int
    name: str
    proofs: tuple[Proof, ...]
    external: str = ""


SCENARIOS = {1: "Personal project", 2: "Research", 3: "Development", 4: "Local AI", 5: "Hybrid AI", 6: "Failure recovery",
             7: "Installation", 8: "Several devices"}

_BACKGROUND_PAGES = ("playwright_before", "playwright_after")
_GATEWAY = ("the cloud model and its company gateway (a second process on this computer)",)
_WORKER = ("the coding agent and the reviewer (fixed answers; see the option for a real one)", "GitHub (a script and a local repository)", PERSON)
_DEVICE = ("the second computer (a second PADOS with data and a process of its own on this one)", "the model of the second computer", PERSON)

STEPS = (
    Step(1, "project", (Proof("map", ("project_created_with_name_only", "markdown_added_inside_the_project"),
                              ("playwright_work_map_resources_live",)),)),
    Step(1, "work map", (Proof("map", ("work_map_projection_has_execution_evidence_and_decision",), ("playwright_work_map_resources_live",)),)),
    Step(1, "task", (Proof("everyday", ("two_projects_filled",), ("playwright_everyday",)),)),
    Step(1, "schedule", (Proof("research", ("a_due_schedule_asks_once_and_runs_after_the_approval", "after_a_pause_one_asks_late_and_one_skips"),
                               ("playwright_research_and_schedules",)),)),
    Step(1, "run", (Proof("background", ("a_started_run_finishes_after_a_server_restart",), _BACKGROUND_PAGES),)),
    Step(1, "artifact", (Proof("background", ("a_spreadsheet_becomes_csv_with_evidence",), _BACKGROUND_PAGES),)),
    Step(1, "progress", (Proof("background", ("only_the_person_closes_a_goal",)),
                         Proof("everyday", ("the_order_is_a_persons_and_the_dates_collide",), ("playwright_everyday",)))),
    Step(2, "document", (Proof("knowledge", ("every_text_format_is_searchable_with_its_anchor", "a_new_version_keeps_old_evidence"),
                               ("playwright_knowledge_live",)),)),
    Step(2, "a running import is cancelled and done again", (
        Proof("knowledge", ("after_the_cancelled_import_the_second_one_is_there_once",), ("playwright_a_running_import_is_cancelled",)),)),
    Step(2, "a scan with an empty page", (
        Proof("knowledge", ("the_scan_is_found_by_its_text_and_names_the_empty_page",), ("playwright_a_scan_names_its_empty_page",)),)),
    Step(2, "knowledge", (Proof("knowledge", ("a_citation_is_proposed_and_decided_by_a_person", "knowledge_survives_a_restart"),
                                ("playwright_knowledge_live",)),)),
    Step(2, "search", (Proof("knowledge", ("the_second_project_learns_nothing_about_the_first",), ("playwright_knowledge_live",)),)),
    Step(2, "search by meaning", (Proof("meaning", (
        "no_question_shares_a_word_with_a_document", "the_model_has_read_every_passage", "a_question_without_a_common_word_finds_its_passage",
        "the_embedding_model_ran_in_the_worker_of_this_server", "without_the_model_the_same_questions_find_nothing"),
        ("playwright_search_by_meaning",)),)),
    Step(2, "answer with a citation", (Proof("chat", ("a_real_answer_streams", "a_reference_resolves_to_a_given_source",
                                                      "a_source_opens_its_passage"), ("playwright_chat_live",), (PERSON,)),)),
    Step(2, "artifact", (Proof("research", ("a_campaign_ends_in_a_report_with_exact_sources",), ("playwright_research_and_schedules",)),)),
    Step(3, "plan", (Proof("factory", ("plan_approved",), (), (PERSON,)),)),
    Step(3, "Git", (Proof("factory", ("only_the_allowed_file_changed",), (), _WORKER),
                    Proof("engine", ("a_check_is_refused_when_the_approved_commit_is_not_the_last_one",), (), (PERSON,)))),
    Step(3, "code", (Proof("factory", ("change_by_the_worker",), (), _WORKER),), "a real coding agent (a cloud model)"),
    Step(3, "test", (Proof("engine", ("a_registered_check_runs_in_the_real_sandbox",), (), (PERSON,)),)),
    Step(3, "review", (Proof("factory", ("change_by_the_worker",), (), _WORKER),), "a real reviewer (a cloud model)"),
    Step(3, "delivery as a draft", (Proof("factory", ("raised_level_is_not_published", "draft_pull_request"), (), _WORKER),), "GitHub"),
    Step(4, "hardware detection", (Proof("map", ("resources_summary_measures_or_says_unknown",), ("playwright_work_map_resources_live",)),)),
    Step(4, "choice of a model", (Proof("chat", ("a_model_is_suggested_with_reasons",), (), (PERSON,)),)),
    Step(4, "load and inference", (Proof("exclusive", ("the_command_of_the_page_starts_it", "the_running_model_is_measured",
                                                       "chat_answers_first", "governed_call_answers_first"), (), (PERSON,)),
                                   Proof("chat", ("a_real_answer_streams", MODEL_PLACE), ("playwright_chat_live",), (PERSON,)))),
    Step(4, "a picture", (Proof("picture", ("the_runtime_says_that_the_model_sees", "the_model_reads_an_attached_picture",
                                            "a_draft_from_a_picture_runs_as_approved_work", MODEL_PLACE),
                                ("playwright_question_about_a_picture",), (PERSON,)),)),
    Step(4, "context limits", (Proof("chat", ("a_question_beyond_the_window_is_refused_before_the_model",
                                                  "a_document_beyond_the_window_is_named_as_left_out"), (), (PERSON,)),)),
    Step(4, "release of the memory", (Proof("exclusive", ("after_the_end_the_model_is_gone", "no_model_server_is_left")),)),
    Step(4, "recovery", (Proof("exclusive", ("a_crash_refuses_every_call", "restore_after_the_crash", "a_second_session_starts",
                                             "chat_answers_second_without_new_measurement"), (), (PERSON,)),)),
    Step(5, "local", (Proof("chat", ("a_real_answer_streams", MODEL_PLACE), ("playwright_chat_live",), (PERSON,)),)),
    Step(5, "routing", (Proof("gateway", ("discovery_and_model_selection", "classification_refusal_confidential_project",
                                          "routes_diagnostics_two_levels"), ("playwright_live_providers_page",), _GATEWAY),
                        Proof("cloud", ("no_offer_while_a_local_model_can_answer", "a_cloud_model_chosen_by_hand_gets_the_question_and_nothing_else"), (), _GATEWAY))),
    Step(5, "escalation with its approval", (Proof("cloud", ("nothing_leaves_before_the_approval", "one_approval_sends_one_question"),
                                                   ("the_page_shows_the_offer_and_the_person_approves",), _GATEWAY),), "a real cloud account"),
    Step(5, "result", (Proof("cloud", ("one_approval_sends_one_question",), ("the_page_shows_the_offer_and_the_person_approves",), _GATEWAY),),
         "a real cloud account"),
    Step(5, "cost and audit", (Proof("cloud", ("the_cost_is_counted_from_the_entered_price", "the_limit_refuses_the_next_call",
                                               "the_audit_names_the_approval_and_not_the_text"), (), _GATEWAY),), "a real cloud account"),
    Step(6, "model failure", (Proof("exclusive", ("a_crash_refuses_every_call", "restore_after_the_crash"), (), (PERSON,)),
                              Proof("chat", ("a_killed_server_leaves_the_partial_answer_interrupted", "asking_again_works_after_the_restart"),
                                    (), (PERSON,)))),
    Step(6, "network failure", (Proof("gateway", ("outage_opens_circuit_and_refuses_without_traffic", "recovery_half_open_then_closed",
                                                  "timeout_unknown_outcome_not_resent", "dropped_connection_no_duplicate_side_effect"),
                                      ("playwright_live_providers_page",), _GATEWAY),)),
    Step(6, "process failure and checkpoint", (Proof("background", ("a_started_run_finishes_after_a_server_restart",
                                                                    "an_approved_request_starts_from_its_id"), ("playwright_after",)),)),
    Step(6, "tool failure and retry", (Proof("work", ("a_stopped_run_is_explained_with_safe_actions", "a_new_plan_finishes_the_tasks"),
                                             ("playwright_work_after_restart",)),)),
    Step(6, "rollback", (Proof("setup", ("upgrade that fails goes back", "an update that is killed at any point")),)),
    Step(6, "consistent data", (Proof("continuous", ("16_everything_survives_a_restart", "19_the_restored_installation_knows_everything"),
                                      (), (KEY, PERSON)),)),
    Step(7, "clean installation", (Proof("continuous", ("01_installed_offline_from_the_packages",)), Proof("setup", ("clean install",)))),
    Step(7, "first start and configuration", (Proof("continuous", ("02_initialized_and_started", "03_browser_paired")),
                                              Proof("accept", ("02_initialized_and_started_at_localhost",),
                                                    ("05_browser_paired_at_localhost",)),
                                              Proof("setup", ("first start, pairing, first project",)))),
    Step(7, "use", (Proof("accept", ("06_a_request_was_executed_and_verified",), ("12_accepted_in_the_control_center",), (KEY, PERSON)),
                    Proof("continuous", ("19b_work_goes_on_in_the_restored_project",), ("19c_every_installed_page_opens_in_a_real_browser",)))),
    Step(7, "restart", (Proof("accept", ("16_after_a_restart_another_request_is_executed",), (), (KEY, PERSON)), Proof("setup", ("restart",)))),
    Step(7, "upgrade", (Proof("setup", ("upgrade with a data migration",)),)),
    Step(7, "backup and restore", (Proof("continuous", ("17_encrypted_backup_made", "18_restored_beside_the_original")),
                                   Proof("setup", ("backup, restore --activate, switch back",)))),
    Step(7, "removal", (Proof("continuous", ("20_program_unchanged_and_uninstall_keeps_the_data",)),
                        Proof("setup", ("uninstall keeps the data, install again", "uninstall with the data")))),
    Step(8, "register", (Proof("device", ("a_device_joins_with_its_code_and_may_do_nothing_yet", "a_device_that_nobody_authorized_gets_no_work",
                                          "a_person_authorizes_it_for_one_project"),
                               (), _DEVICE),), "a second computer"),
    Step(8, "discover", (Proof("device", ("the_home_computer_sees_its_models_and_state",), ("the_page_shows_the_device_and_its_work",), _DEVICE),), "a second computer"),
    Step(8, "schedule on a device", (Proof("device", ("approved_work_is_sent_to_the_device",), (), _DEVICE),), "a second computer"),
    Step(8, "remote execution and result", (Proof("device", ("the_device_did_the_work_and_gave_a_receipt",),
                                                 ("the_page_shows_the_device_and_its_work",), _DEVICE),), "a second computer"),
    Step(8, "disconnect and recovery", (Proof("device", ("a_lost_device_is_noticed", "the_device_comes_back_and_works_again"),
                                               ("the_page_shows_the_device_and_its_work",), _DEVICE),),
         "a second computer"),
    Step(8, "phone", (Proof("phone", ("the_accepted_result_is_in_the_project_state", "refusals_hold"), ("playwright_phone_to_accepted_result",),
                            ("the phone (a browser window of its size)", KEY)),), "a phone"),
)
