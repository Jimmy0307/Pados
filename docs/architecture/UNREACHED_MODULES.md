# Modules that no page, command or work reaches

Nothing in this list is offered to a person. No page and no guide may promise it. Nothing was deleted: the last column is a
recommendation, and the owner decides.

"Not reached" means: following the imports, also the late ones, from the command line (`pados`), the server, the installer
(`python -m pados.install`), the workers PADOS starts, the kinds of work and the release tools, the module is never met.
`tests/capability/test_unreached_modules.py` repeats this for every module named in the first column. When someone connects a
module, that test fails until its row is removed.

Recommendations: **keep** = tested contract that a planned part needs; **remove later** = replaced by something else, or never
used; **decide** = the owner chooses between finishing and removing.

## Not reached

| Module | What it is | Who imports it | Tests | Recommendation |
| --- | --- | --- | --- | --- |
| `pados.agents.loop`, `pados.agents.maker_checker`, `pados.agents.registry` | First agent loop, before the governed loop (C-12) | nobody | tests/integration/test_single_agent_loop.py, test_maker_checker.py, tests/unit/test_agent_registry_scheduler.py | remove later: `pados.loop` and `pados.dev_factory` replaced it |
| `pados.core.context_compiler`, `pados.core.dependency_graph`, `pados.core.resource_guard`, `pados.core.resource_scheduler`, `pados.core.router`, `pados.core.scheduler` | Early helpers, 8 to 33 lines each (C-53) | `agents.loop` and each other | tests/unit/test_agent_registry_scheduler.py, tests/capability/test_fabric_boundaries.py, tests/security/test_p6_6_adversarial.py | remove later, together with `agents` |
| `pados.wiki.service` | Writes a wiki from files (C-53) | nobody | tests/integration/test_indexer.py | remove later: knowledge pages and the Obsidian export replaced it |
| `pados.knowledge.adapters` | Adapter between two old knowledge forms (C-53) | nobody | tests/consolidation/test_boundaries.py | remove later: `pados.project_knowledge` replaced it |
| `pados.corpus.runtime` | First import of documents (C-53) | nobody | tests/unit/test_p6_15_corpus_runtime.py | remove later: `pados.project_knowledge` replaced it |
| `pados.work_protocol.planning`, `pados.work_protocol.recommendations` | Recommendations about how to split work (C-53) | `capability_loop.assessment` | tests/work_protocol/test_planning_recommendations.py | remove later |
| `pados.lifecycle.propagation` | What else must go when a source is deleted (C-53) | nobody | tests/lifecycle/test_propagation.py | keep: deleting a source everywhere needs it |
| `pados.lifecycle.inventory` | List of every place where PADOS writes, checked by tests (C-53) | nobody | tests/herdr/test_cr06_findings.py and 3 more | keep: it is a check, not a function |
| `pados.lifecycle.storage_index`, `pados.lifecycle.storage_report` | Placement of files on slower storage (C-53) | nobody | tests/lifecycle/test_storage_flexibility_v1plus.py | decide: `pados storage move-backup` covers the one case in use |
| `pados.capability.pack`, `pados.capability.pack_operability`, `pados.capability_loop.assessment`, `pados.capability_loop.lifecycle` | Capability Pack V1: a way to describe and register a pack (C-30) | the `pack.py` files below | tests/capability/test_pack_v1_contract.py, test_op009_pack_operability.py, tests/capability_loop/test_assessment.py | remove later: kinds of work (`WORK_KINDS`) are how a pack is offered |
| `pados.packs.files.pack`, `pados.packs.problem_solving.pack`, `pados.packs.reference.pack` | Pack V1 descriptions of three packs (C-30) | document pipeline below | tests/capability/test_op009_pack_operability.py, tests/packs/files/test_files_pack.py | remove later, with Pack V1. The packs themselves are in use through their kinds of work |
| `pados.capability.operator_cli`, `pados.capability.operator_decisions` | A person's decision to promote a capability (C-52). Started only as `python -m pados.capability.operator_cli`; no page, no `pados` command and no kind of work uses the decision | nobody | tests/capability/operator_support.py and the tests that use it | decide: join to kinds of work, or remove |
| `pados.training.backends`, `pados.training.contracts`, `pados.training.decisions`, `pados.training.evaluation`, `pados.training.jobs`, `pados.training.operator`, `pados.training.operator_cli`, `pados.training.registry` | Training of models (C-54). On Windows every decision is refused | each other; started only as `python -m` | tests/training | decide: keep as an experiment, or remove |
| `pados.learning.advisor`, `pados.learning.external_outcomes` | Advice about a model from earlier results (C-55) | nobody | tests/learning/test_advisor.py, test_external_outcomes.py | decide: use for advice about models, or remove |
| `pados.enterprise.pipeline`, `pados.enterprise.extraction`, `pados.enterprise.context` | Evidence from company sources, step by step (C-56) | document pipeline below | tests/enterprise | remove later: the kind of work "Evidence pack" does this for documents of a project |
| `pados.packs.intelligence.wiring`, `pados.packs.intelligence.report`, `pados.packs.intelligence.template`, `pados.packs.intelligence.provenance`, `pados.packs.document_intelligence.wiring`, `pados.packs.document_intelligence.workflow`, `pados.packs.document_intelligence.deterministic_stages`, `pados.packs.document_intelligence.model_stages`, `pados.packs.document_intelligence.evidence`, `pados.packs.document_intelligence.ranking`, `pados.packs.document_intelligence.boundary`, `pados.packs.document_intelligence.model_worker`, `pados.packs.document_intelligence.worker_isolation`, `pados.packs.retrieval.engines`, `pados.packs.retrieval.lexical`, `pados.packs.extraction.table_dataset`, `pados.packs.algorithms.explanation`, `pados.packs.local_inference.adapter` | The document pipeline as steps of the capability fabric, with the cross-encoder that stays in SHADOW | each other | tests/pipeline, tests/packs/document_intelligence | keep until the owner decides about reranking; `model_worker` and `worker_isolation` are the only isolated way to run a model file |
| `pados.packs.ocr.pipeline`, `pados.packs.ocr.lineage`, `pados.packs.ocr.reference`, `pados.packs.ocr.fixture`, `pados.packs.ocr.text_layer` | Reading of scanned documents as steps of the fabric | document pipeline above | tests/packs/ocr | keep with the document pipeline. Reading a scan in the product uses `packs.ocr.engines` and `packs.ocr.raster` |
| `pados.sandbox.adapter`, `pados.sandbox.exchange`, `pados.sandbox.policy` | A general sandbox contract with a simulated runner | each other | tests/sandbox | remove later: `pados.dev_factory` has the real sandbox |
| `pados.machines.privilege` | Commands with administrator rights on another computer, each with one approval (C-58) | nobody | tests/machines/test_privilege.py | decide: only useful if PADOS gets such commands |
| `pados.compute_node.public`, `pados.connectivity.adapter` | Early entry points for compute nodes and for a missing connection in the Product Loop, which uses `pados.compute_node.product_maker` | nobody | tests/compute_node | remove later, with the Product Loop |
| `pados.local_intelligence.audit`, `pados.local_intelligence.runtime_evidence` | Tools for the measurement of models; `audit` is used by `scripts/stage_b` | scripts only | tests/local_intelligence | keep: tools, not a function |
| `pados.remote.simulated` | Stand-in for tests of remote control | tests | tests/remote | keep: test support |
| `pados.operability.mutations` | Table of every route that changes something, checked by a test | nobody | tests/operability/test_op004_mutation_inventory.py | keep: it is a check |

`pados.remote.serve` is not in the table: a person starts it as `python -m pados.remote.serve` (`docs/remote/`).

## Reached, but without a page or a command

| Part | Who can call it | Tests | Recommendation |
| --- | --- | --- | --- |
| Product Loop, `POST /product-loop/runs` (C-11) | Only with `PADOS_PRODUCT_LOOP_ENABLED=true` and the control token. Off by default | tests/security/test_product_loop_opt_in.py, tests/unit/test_consolidation_product_loop.py | keep internal; the development factory is the way to change code |
| Graph, intent and reuse routes, `/api/graph/*` (C-13) | The control token. No page and no command calls them | tests/unit/test_graph_context_budget.py, tests/security/test_local_route_credentials.py | keep internal, remove later |
| `POST /control/task-goals`, `POST /control/task-plans`, `GET /control/sync/events`, `POST /control/projections/render`, `POST /context/assemble` (C-57) | The control token. Some have a twin on the command line. `docs/product/LOCAL_USAGE_GUIDE.md` names the first two as "API only" | tests/unit/test_api.py | keep as a developer interface; goals and plans of a person use `/control/projects/{id}/goals` |
| `rollback_policy` of a plan (C-26) | It is stored with the plan and nothing carries it out. No page shows it | tests/unit/test_p6_10_loop_engine.py | remove the field at the next change of the schema. To undo work: discard it on the factory page, or restore a backup |
| `ProjectControllerService.run_cycle` in `pados.project_goal.service` (C-06) | Nobody. After a failed run the page of the goal offers a new plan from what is left, and a person decides that a goal is reached | tests/integration/test_p6_11_controller_postgres.py, tests/integration/test_p6_11_human_gate_postgres.py | remove later, together with these tests: they are the evidence of phase P6.11 |
