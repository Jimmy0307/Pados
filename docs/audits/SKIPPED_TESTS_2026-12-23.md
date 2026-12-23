# Tests skipped on Windows at the validated baseline (2026-12-23)

Source: the full Windows suite at `01c48cf` (5858 tests, 0 failures, 155 skipped). The branch added no `xfail`.

| Class | Tests |
|---|---|
| Platform-specific (POSIX or Linux only) | 126 |
| Platform-specific (needs the Windows symlink privilege) | 16 |
| Other (file kept out of the public repository) | 5 |
| Optional dependency | 5 |
| Explicitly disabled capability | 2 |
| Other (private evidence archive) | 1 |
| External credential | 0 |
| Hardware required | 0 |

The POSIX and Linux tests run in the hosted Linux job. Skips in the hosted jobs are listed in their own logs.

## Platform-specific (POSIX or Linux only)

| Module | Test | Reason |
|---|---|---|
| `tests/capability/test_execution_ledger` | `test_an_unsafe_or_linked_ledger_file_is_refused` | POSIX modes and links |
| `tests/capability/test_fabric_cr13b_decisions` | `test_cr13b02_ledger_is_owner_only` | POSIX owner/mode bits |
| `tests/consolidation/test_boundaries/ContextTests` | `test_symlink_and_fifo_are_not_context` | POSIX_SUITE: POSIX symlink/FIFO fixtures; Windows reparse cases live in tests/platform |
| `tests/consolidation/test_boundaries/IntegrationBoundaryTests` | `test_handoff_rechecks_bytes_and_rejects_missing_artifacts` | POSIX_SUITE: POSIX symlink/FIFO fixtures; Windows reparse cases live in tests/platform |
| `tests/dev_factory/test_sandbox` | `test_second_3_the_kernel_interface_is_filtered` | the Linux system-call filter |
| `tests/herdr/test_cr06_findings` | `test_cr06_h01_ref_key_is_a_private_random_file_created_on_first_use` | POSIX process groups / permission bits |
| `tests/herdr/test_cr06_findings` | `test_cr06_h01_unsafe_ref_key_files_are_refused` | POSIX process groups / permission bits |
| `tests/herdr/test_cr06_findings` | `test_cr06_m01_installed_is_separate_from_runtime_availability` | POSIX process groups / permission bits |
| `tests/herdr/test_cr06_findings` | `test_cr06_m02_fifo_in_place_of_the_store_never_blocks` | POSIX process groups / permission bits |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_missing_waitid_fails_before_spawning` | POSIX process groups / permission bits |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_timeout_kills_descendants` | non-reaping waitid is unavailable |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_descendants_die_after_a_normal_exit_and_on_the_output_cap` | non-reaping waitid is unavailable |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_one_deadline_covers_reading_and_waiting` | non-reaping waitid is unavailable |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_bounded_run_caps_output_and_reports_exit_status` | non-reaping waitid is unavailable |
| `tests/herdr/test_cr06_findings` | `test_cr06_m04_child_gets_a_minimal_environment` | non-reaping waitid is unavailable |
| `tests/herdr/test_store` | `test_store_file_is_owner_only_and_written_atomically` | POSIX permission bits |
| `tests/identity/test_store` | `test_store_files_are_owner_only` | POSIX permission bits only: on Windows os.chmod toggles only the read-only flag; the store's protected DACL is |
| `tests/identity/test_store_protection` | `test_the_directory_is_0700_from_creation_whatever_the_umask` | POSIX mode bits and uids: on Windows os.chmod only toggles the read-only flag; the DACL tests above cover win3 |
| `tests/identity/test_store_protection` | `test_a_store_open_to_group_or_others_is_refused[.-488]` | POSIX mode bits and uids: on Windows os.chmod only toggles the read-only flag; the DACL tests above cover win3 |
| `tests/identity/test_store_protection` | `test_a_store_open_to_group_or_others_is_refused[.-449]` | POSIX mode bits and uids: on Windows os.chmod only toggles the read-only flag; the DACL tests above cover win3 |
| `tests/identity/test_store_protection` | `test_a_store_open_to_group_or_others_is_refused[sessions.json-416]` | POSIX mode bits and uids: on Windows os.chmod only toggles the read-only flag; the DACL tests above cover win3 |
| `tests/identity/test_store_protection` | `test_a_store_open_to_group_or_others_is_refused[server.key-388]` | POSIX mode bits and uids: on Windows os.chmod only toggles the read-only flag; the DACL tests above cover win3 |
| `tests/launcher/test_start_pados_linux` | `test_start_status_and_stop_of_the_whole_group` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_another_program_is_not_taken_for_pados[change0]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_another_program_is_not_taken_for_pados[change1]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_another_program_is_not_taken_for_pados[change2]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_a_program_that_ends_while_starting_is_reported` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_problems_are_listed_with_their_fix_and_nothing_starts` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_a_reused_process_id_is_never_signalled` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_bad_arguments_are_refused[arguments0]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_bad_arguments_are_refused[arguments1]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_bad_arguments_are_refused[arguments2]` | a Linux launcher |
| `tests/launcher/test_start_pados_linux` | `test_bad_arguments_are_refused[arguments3]` | a Linux launcher |
| `tests/learning/test_cr11_learning` | `test_cr11_ol05_permissive_or_foreign_files_are_refused` | POSIX ownership and permission bits |
| `tests/learning/test_store` | `test_files_are_owner_only` | POSIX permission bits |
| `tests/lifecycle/test_cr02b` | `test_cr02b_f07_unlink_verified_refuses_a_swap_after_open` | post-open name verification requires POSIX dir_fd backend |
| `tests/lifecycle/test_purge` | `test_plan_is_deterministic_dry_run[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_apply_requires_the_exact_approved_hash[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_apply_deletes_expired_items_and_is_idempotent[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_apply_never_deletes_r2_or_r3_even_in_a_hash_consistent_plan[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f01_intermediate_directory_swapped_for_link_before_apply[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f01_swap_after_validation_cannot_redirect_unlink[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f05_apply_uses_the_plans_bound_policy[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f07_replaced_file_with_restored_mtime_is_not_deleted[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_staging_records_follow_their_own_class[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f06_unapproved_file_added_to_a_staged_record_is_never_deleted[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f11_staged_records_are_bounded_and_read_without_following_links[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f11_top_level_enumeration_is_budgeted[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_rejected_payload_purge_is_two_phase_and_idempotent[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f04_reference_appearing_after_reserve_rolls_back[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_cr02_f10_interrupted_purge_requires_explicit_recovery[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/lifecycle/test_purge` | `test_io_failure_is_reported_per_item[descriptor]` | POSIX descriptor backend requires dir_fd; Windows path_fallback cases cover semantics |
| `tests/machines/test_cr07b` | `test_cr07b_mc02_symlinked_or_writable_ancestor_is_refused` | POSIX ownership and mode bits |
| `tests/machines/test_inventory` | `test_inventory_and_known_hosts_are_owner_only` | POSIX permission bits |
| `tests/machines/test_inventory` | `test_symlinked_inventory_is_refused` | POSIX permission bits |
| `tests/machines/test_privilege` | `test_cr07_mc02_ledger_files_must_be_owner_only_in_a_protected_parent` | POSIX ownership and mode bits |
| `tests/machines/test_privilege` | `test_cr07_mc02_symlinked_ledger_is_refused` | POSIX ownership and mode bits |
| `tests/machines/test_privilege` | `test_operator_registry_must_be_owner_only` | POSIX ownership and mode bits |
| `tests/packs/document_intelligence/test_di_worker_isolation` | `test_the_linux_worker_carries_the_address_space_limit_and_the_filter` | RLIMIT_AS + seccomp containment needs Linux on x86_64 or aarch64 |
| `tests/packs/document_intelligence/test_di_worker_isolation` | `test_linux_limits_not_observed_from_outside_fail_closed` | RLIMIT_AS + seccomp containment needs Linux on x86_64 or aarch64 |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_applies_every_limit_before_it_reads_stdin` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_refuses_to_run_when_limits_cannot_be_applied[setrlimit-raises]` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_refuses_to_run_when_limits_cannot_be_applied[not-read-back]` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_refuses_to_run_when_limits_cannot_be_applied[malformed]` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_refuses_to_run_when_limits_cannot_be_applied[missing]` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_worker_refuses_to_run_when_limits_cannot_be_applied[extra]` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_real_worker_without_valid_limits_exits_before_doing_anything` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_launcher_applies_the_limits_and_execs_only_an_absolute_binary` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_launch_from_a_multithreaded_parent_holding_a_lock` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_wall_deadline_starts_before_the_spawn` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_pdf_worker_cannot_create_a_process_or_a_thread` | RLIMIT_NPROC is not enforced for a privileged uid |
| `tests/packs/ocr/test_ocr_containment` | `test_engine_cannot_create_descendants_by_default` | RLIMIT_NPROC is not enforced for a privileged uid |
| `tests/packs/ocr/test_ocr_containment` | `test_setsid_escape_cannot_be_attempted` | RLIMIT_NPROC is not enforced for a privileged uid |
| `tests/packs/ocr/test_ocr_containment` | `test_decoded_text_is_budgeted_per_page_and_in_total` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_containment` | `test_figure_scan_bounds_the_xobjects_it_examines` | POSIX rlimits / process groups |
| `tests/packs/ocr/test_ocr_cr15c` | `test_privileged_process_refuses_without_spawning` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_privileged_child_refuses_before_any_limit_is_set` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_child_runs_with_no_new_privileges_and_no_process_creation` | Linux capability sets / prctl |
| `tests/packs/ocr/test_ocr_cr15c` | `test_executable_validation_refuses_unsafe_targets` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_symlinked_or_non_regular_engine_is_refused_without_spawning` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_popen_returning_after_the_deadline_kills_the_child_at_once` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_reaping_after_the_kill_is_bounded` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_decompression_bomb_is_refused_before_text_extraction[one-bomb-stream]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_decompression_bomb_is_refused_before_text_extraction[array-over-the-page-cap]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_runs_in_the_isolated_worker_and_returns_a_result` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[hog-limits0-ENGINE_BUDGET_EXCEEDED]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[spin-limits1-ENGINE_TIMEOUT]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[leaky-limits2-ENGINE_FAILED]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[leaky_code-limits3-ENGINE_FAILED]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[timeout_code-limits4-ENGINE_TIMEOUT]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[not_a_mapping-limits5-ENGINE_OUTPUT_INVALID]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[not_json-limits6-ENGINE_OUTPUT_INVALID]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_failures_are_bounded_and_closed[missing_function-limits7-ENGINE_BINDING_IMPORT_FAILED]` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_cr15c` | `test_binding_cannot_create_threads_or_processes` | POSIX rlimits; Windows fails closed (PENDING) |
| `tests/packs/ocr/test_ocr_isolation` | `test_expensive_pdf_worker_is_killed_by_its_budget[cpu]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_expensive_pdf_worker_is_killed_by_its_budget[deadline]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_expensive_pdf_worker_is_killed_by_its_budget[memory]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_expensive_pdf_worker_is_killed_by_its_budget[stderr_flood]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_expensive_pdf_worker_is_killed_by_its_budget[stdout_flood]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_text_and_figure_parsing_share_the_bounded_worker[text-layer]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_text_and_figure_parsing_share_the_bounded_worker[figures]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_malformed_worker_replies_fail_closed` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_runner_applies_rlimits_and_a_minimal_environment` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_runner_cuts_output_at_the_cap_and_kills_the_group` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_success_path_uses_stdin_and_parses_tsv` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_overruns_are_cut_and_killed[stdout-flood]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_overruns_are_cut_and_killed[stderr-flood]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_overruns_are_cut_and_killed[hang]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_overruns_are_cut_and_killed[hang-after-refused-fork]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/packs/ocr/test_ocr_isolation` | `test_fake_tesseract_overruns_are_cut_and_killed[memory]` | POSIX rlimits / process groups; Windows PENDING |
| `tests/platform/test_safe_workspace_fs` | `test_posix_case_variant_is_a_distinct_missing_name` | POSIX_SUITE |
| `tests/platform/test_safe_workspace_fs` | `test_posix_fifo_fails_closed` | POSIX_SUITE |
| `tests/release_supply_chain/test_deploy_verify` | `test_cr04_sc03_symlinks_fifos_and_symlinked_directory_are_refused` | POSIX no-follow staging |
| `tests/release_supply_chain/test_deploy_verify` | `test_cr04_sc03_source_changes_after_staging_do_not_matter_but_staged_changes_do` | POSIX permissions |
| `tests/release_supply_chain/test_deploy_verify` | `test_cr04_sc03_extra_staged_file_is_detected` | POSIX permissions |
| `tests/release_supply_chain/test_deploy_verify` | `test_cr04_sc09_concurrent_consumption_succeeds_exactly_once` | fork start method |
| `tests/security/test_hardening_cr05` | `test_cr05_fifo_swapped_in_after_the_check_cannot_block_the_open` | POSIX file-descriptor semantics |
| `tests/security/test_hardening_cr05` | `test_cr05_ledger_and_lock_links_are_refused` | POSIX file-descriptor semantics |
| `tests/security/test_hardening_cr05` | `test_cr05_lock_is_private_and_unreplaceable` | POSIX file-descriptor semantics |
| `tests/security/test_init_env_private_from_creation` | `test_env_is_owner_only_without_relying_on_a_later_chmod` | POSIX permission bits |
| `tests/security/test_init_env_private_from_creation` | `test_force_does_not_write_credentials_into_a_world_readable_file` | POSIX permission bits |
| `tests/security/test_init_env_private_from_creation` | `test_force_does_not_write_the_control_token_into_a_world_readable_file` | POSIX permission bits |
| `tests/security/test_pr19_review_hardening` | `test_init_writes_credentials_owner_only` | POSIX permission bits |
| `tests/security/test_r19_7_reference_probe_fifo` | `test_a_fifo_named_md_is_reported_unreadable_and_never_blocks` | POSIX FIFOs only |
| `tests/security/test_r19_7_reference_probe_fifo` | `test_regular_files_still_read_normally` | POSIX FIFOs only |
| `tests/training/test_cr12c_tp02_operator_session` | `test_real_session_reports_this_process_and_is_not_interactive_under_pytest` | POSIX account lookup |

## Platform-specific (needs the Windows symlink privilege)

| Module | Test | Reason |
|---|---|---|
| `tests/capability/test_capability_contract` | `test_cf09_artifact_store_validates_before_write_and_refuses_links` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/herdr/test_store` | `test_symlinked_store_file_is_refused` | symlinks unavailable |
| `tests/identity/test_store` | `test_a_linked_store_document_is_refused` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/learning/test_store` | `test_links_are_refused` | symlink creation needs privileges on Windows |
| `tests/lifecycle/test_storage_accounting` | `test_file_symlinks_are_never_followed_out_of_a_root` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/lifecycle/test_tombstones` | `test_linked_ledger_is_refused` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/packs/document_intelligence/test_di_model_pin` | `test_a_symlinked_model_file_refuses` | creating symlinks needs a privilege on Windows |
| `tests/platform/test_safe_workspace_fs` | `test_symlink_escape_is_rejected` | SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/release_supply_chain/test_release_manifest` | `test_unknown_or_symlinked_release_files_fail_closed` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/release_supply_chain/test_release_manifest` | `test_web_bundle_is_byte_reproducible` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/release_supply_chain/test_secret_scan` | `test_symlinks_and_binaries_are_skipped` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/remote/test_remote_boundaries` | `test_bulk_inbox_registers_external_transfer_and_rejects_symlinks` | symlink creation not permitted on this host (Windows without the privilege) |
| `tests/security/test_hardening_staging` | `test_bulk_inbox_symlink_swapped_in_after_the_check_is_not_followed` | symlink creation not permitted on this host |
| `tests/security/test_pr19_review_hardening` | `test_init_refuses_to_write_the_control_token_through_a_link` | creating symbolic links needs a privilege on this platform |
| `tests/training/test_cr12b_tp01_binding_and_anchor` | `test_file_anchor_is_monotonic_and_fails_closed` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |
| `tests/training/test_jobs` | `test_symlinked_log_is_refused` | WINDOWS_SYMLINK_PRIVILEGE_UNAVAILABLE: [WinError 1314] 用戶端沒有這項特殊權限。: '<temp path> |

## Other (file kept out of the public repository)

| Module | Test | Reason |
|---|---|---|
| `tests/local_intelligence/test_measured_execution_contract` | `test_the_accepted_m3_profile_still_loads_with_its_id_and_is_refused` | internal evidence: runtime/** is not part of the public export |
| `tests/security/test_p6_6_adversarial` | `test_release_zip_preserves_source_tree_paths` | config/release_manifest.json is an internal release manifest, not part of the public export |
| `tests/security/test_p6_6_adversarial` | `test_release_zip_excludes_logs_caches_and_secret_fixtures` | config/release_manifest.json is an internal release manifest, not part of the public export |
| `tests/unit/test_p6_15_corpus_runtime` | `test_launcher_uses_literal_argument_forwarding_and_isolated_target` | milestone-specific launcher, not part of the public export |
| `tests/unit/test_release_package` | `test_release_package_preserves_tree_and_excludes_runtime_content` | config/release_manifest.json is an internal release manifest, not part of the public export |

## Optional dependency

| Module | Test | Reason |
|---|---|---|
| `tests/packs/ocr/test_ocr_raster_candidate` | `test_a_page_renders_to_a_png_of_the_expected_size` | needs pypdfium2 |
| `tests/packs/ocr/test_ocr_raster_candidate` | `test_refusals_are_closed_codes[fixture-9-kwargs0-RASTER_PAGE_OUT_OF_RANGE]` | needs pypdfium2 |
| `tests/packs/ocr/test_ocr_raster_candidate` | `test_refusals_are_closed_codes[not a pdf-1-kwargs1-RASTER_PDF_UNREADABLE]` | needs pypdfium2 |
| `tests/packs/ocr/test_ocr_raster_candidate` | `test_refusals_are_closed_codes[fixture-1-kwargs2-RASTER_TOO_LARGE]` | needs pypdfium2 |
| `tests/packs/ocr/test_ocr_raster_candidate` | `test_live_scanned_pdf_ocr` | live OCR needs a Tesseract binary (PADOS_TESSERACT) |

## Explicitly disabled capability

| Module | Test | Reason |
|---|---|---|
| `tests/herdr/test_adapter` | `test_command_source_presence_and_missing_install_never_execute` | the command source is disabled on Windows |
| `tests/herdr/test_adapter` | `test_command_source_passes_the_fixed_argv_without_a_shell` | the command source is disabled on Windows |

## Other (private evidence archive)

| Module | Test | Reason |
|---|---|---|
| `tests/local_intelligence/test_profile_builder` | `test_real_m2_1_archive_verifies_and_builds` | set PADOS_M2_1_EVIDENCE_ZIP to the accepted M2.1 archive to run |
