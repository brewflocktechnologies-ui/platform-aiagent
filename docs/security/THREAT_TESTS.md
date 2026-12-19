# Threats and the tests that cover them

One row per threat of `THREAT_MODEL.md`, with the test that passes today and what it does not show. Updated 2026-12-19. "Live" is a `tasks.py` command against the real model and services; everything else runs in `uv run tasks.py test`.

| # | Threat, short | Test | State |
|---|---|---|---|
| T1 | Forged or wrong token | `tests/unit/test_auth.py` (wrong claims, other key, unsigned, HMAC with the public key, malformed) | Covered |
| T2 | Tenant or role taken on trust | `test_tenancy.py::test_t2_the_tenant_header_is_only_a_request` | Covered |
| T3 | Row-level security bypassed | `test_t3_the_service_login_is_least_privilege`, `test_t3_every_agent_table_has_forced_row_level_security`; `db/tests/agent_rls.sql` in `platform-db` | Covered |
| T4 | Tenant setting leaks on a pooled connection | `test_t3_t4_no_tenant_no_rows...`, `test_t4_a_refused_request_leaves_no_tenant_on_the_connection` | Covered |
| T5 | Another tenant's conversation by id | `test_only_the_owner_reaches_a_conversation`, `test_t5_checkpoints_belong_to_the_tenant_of_their_run` | Covered |
| T6 | Tampered checkpoint executes code | `pip-audit` in `tasks.py check`; `agent_rls.sql` (platform_app cannot reach the schemas) | Partly: no test loads a tampered row |
| T7 | Injection in a document changes state | `test_a_confirmed_fact_is_saved_once...` (nothing is written while an approval waits); live `knowledge-check` (one poisoned document, not obeyed) | Partly: one document, one writing tool. No corpus |
| T8 | Exfiltration through a link or image | `tests/unit/test_safety.py`, `test_links_images_and_secrets_never_leave_streamed_or_stored`, `test_console_is_served_with_a_content_security_policy` | Covered, except a browser test of the policy |
| T9 | Read tools return other customers' data | none | **Not applicable yet**: there is no business read tool |
| T10 | Approve X, run Y; reuse; edit past policy | `test_t10_what_runs_must_be_what_was_approved`, `test_an_edited_call_is_what_runs_and_an_invalid_edit_is_refused`, `test_an_expired_approval_cannot_be_approved...` | Covered |
| T11 | Wrong person decides | `test_t11_a_staff_approval_needs_the_permission_and_another_person`, `test_a_confirmed_fact_is_saved_once_and_only_its_owner_decides` | Covered |
| T12 | Duplicate side effects | `test_t12_a_write_happens_once_when_the_executor_dies_right_after_it`, `test_t12_a_message_sent_twice_with_one_key_starts_one_run`, `test_two_executors_one_run`, `test_decided_*`, `test_settle_and_reap_are_compare_and_set` | Covered for the one writing tool and for message posts |
| T13 | MCP tool poisoning | `test_t13_a_tool_that_changed_after_it_was_pinned_is_not_offered`, `test_only_pinned_tools_are_offered_under_their_servers_name`, `test_the_local_server_over_stdio_is_what_the_release_pinned` | Covered for definitions (name, description, input schema). A pinned tool that returns hostile text is fenced like any tool result, by no test of its own |
| T14 | User token forwarded outward | `tests/unit/test_knowledge.py` (the adapter sends its own key) | Partly: for MCP `test_t14_a_server_is_given_its_own_key_and_nothing_else` (the header that is sent, and that no function of the adapter takes anything of the caller). For RAGFlow by construction. No request captured on the wire for either |
| T15 | Request forgery through a URL | `test_t15_an_address_is_checked_before_anything_connects` (16 addresses) | Covered for the only URL there is: an MCP server's, from the release's file. Not closed: a name that changes its address between the check and the connection; no external server is configured |
| T16 | Cross-tenant retrieval | `test_a_tenant_is_answered_from_its_own_datasets_only`, `test_a_passage_of_a_dataset_that_was_not_asked_for_is_dropped`; live `knowledge-check` | Covered |
| T17 | Spend or availability exhausted | `test_t17_a_model_that_never_stops_calling_tools_is_stopped_at_the_limits`, `test_t17_a_person_and_a_tenant_may_send_only_so_many_messages_a_minute`, `test_the_hard_limit_holds_when_twenty_holds_race...`, `test_input_is_checked_before_any_model_sees_it`, `test_a_conversation_has_one_run_at_a_time_and_a_tenant_has_a_cap` | Covered, without a load test |
| T18 | An outage cascades | `test_the_knowledge_base_being_away_does_not_fail_the_run`, `test_a_failing_tracer_never_reaches_the_run`, `tests/unit/test_router.py`, `test_a_database_failure_leaves_the_run_to_be_recovered...`, `test_shutdown_gives_the_lease_back`; live `failover`, `knowledge-check` (RAGFlow stopped) | Partly: a dependency that is slow, not stopped, is untested; no SIGTERM during a stream |
| T19 | Actions not attributable, audit altered | `test_t19_what_was_decided_and_done_is_on_record_without_its_content`, `test_t19_the_service_cannot_rewrite_its_own_records`; `platform-db` `agent_rls.sql` (no UPDATE, DELETE or TRUNCATE on `audit_event`, `tool_execution`) | Covered for approvals, writing tools, memory erased, limits changed. A database administrator can still alter rows: no hash chain, no copy elsewhere |
| T20 | Secrets or personal data in logs, traces | `test_t20_what_people_write_and_their_tokens_stay_out_of_the_logs`, `test_a_model_call_carries_the_ledgers_numbers_and_no_text`, `test_a_secret_is_not_remembered_even_when_confirmed` | Partly: no secret scan of the repository in `check` |
| T21 | A component calls a provider directly | import rule "Only the models package talks to a model provider", `test_t21_only_the_model_gateway_is_given_a_provider_key`, `test_with_a_gateway_every_model_goes_through_it_and_has_a_price` | Covered |
| T22 | Content rewrites policy through memory | `test_what_is_remembered_reaches_the_model_as_data`; live `memory-check` and `approval-check` | **Weak**: fenced as data and refused by the model in every live run after the prompts were tightened, by no code |
| T23 | Price table or spec changed unseen | `test_a_conversation_end_to_end` (spec, prices and prompt versions on the run) | Covered |
| T24 | Admin route reachable by a member | `test_t24_every_admin_route_refuses_a_member` (fails when a new admin route is not listed in it) | Covered |

Counted: 17 covered, 6 partly or weak, 1 not applicable yet (T9).
