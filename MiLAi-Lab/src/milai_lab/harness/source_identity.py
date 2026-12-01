"""Explicit canonical source registration for current request and memory consumers."""

CONTRACT_SOURCE_FILES = (
    "src/milai_lab/contracts/__init__.py",
    "src/milai_lab/contracts/arms.py",
    "src/milai_lab/contracts/benchmark.py",
    "src/milai_lab/contracts/common_boundary.py",
    "src/milai_lab/contracts/correction_relation.py",
    "src/milai_lab/contracts/memory.py",
    "src/milai_lab/contracts/memory_backend.py",
    "src/milai_lab/contracts/operations.py",
    "src/milai_lab/contracts/protocol.py",
    "src/milai_lab/contracts/public_memory_contracts.py",
    "src/milai_lab/contracts/read_protocol.py",
    "src/milai_lab/contracts/records.py",
    "src/milai_lab/contracts/request.py",
    "src/milai_lab/contracts/scope.py",
    "src/milai_lab/contracts/tool_schema_communication.py",
)
MEMORY_SOURCE_FILES = (
    "src/milai_lab/memory/__init__.py",
    "src/milai_lab/memory/activation.py",
    "src/milai_lab/memory/dependency_groups.py",
    "src/milai_lab/memory/edit_units.py",
    "src/milai_lab/memory/embeddings.py",
    "src/milai_lab/memory/episodes.py",
    "src/milai_lab/memory/evidence_quotes.py",
    "src/milai_lab/memory/external_support.py",
    "src/milai_lab/memory/functional.py",
    "src/milai_lab/memory/functional_maintenance.py",
    "src/milai_lab/memory/functional_state.py",
    "src/milai_lab/memory/literal_projection.py",
    "src/milai_lab/memory/mcp.py",
    "src/milai_lab/memory/observation.py",
    "src/milai_lab/memory/presentation.py",
    "src/milai_lab/memory/read_tools.py",
    "src/milai_lab/memory/reader_projection.py",
    "src/milai_lab/memory/request_text.py",
    "src/milai_lab/memory/retrieval.py",
    "src/milai_lab/memory/retrieval_request.py",
    "src/milai_lab/memory/service.py",
    "src/milai_lab/memory/service_tools.py",
    "src/milai_lab/memory/source_materials.py",
    "src/milai_lab/memory/source_times.py",
    "src/milai_lab/memory/revision_store.py",
    "src/milai_lab/memory/strict_tools.py",
    "src/milai_lab/memory/support_display.py",
    "src/milai_lab/memory/working_set.py",
)
MEMORY_FACADE_FILES = (
    "src/milai_lab/baselines/langmem_mcp.py",
    "src/milai_lab/baselines/langmem_revision_store.py",
    "src/milai_lab/baselines/langmem_strict_tools.py",
)
INTEGRATION_SOURCE_FILES = (
    "src/milai_lab/integrations/__init__.py",
    "src/milai_lab/integrations/memory/__init__.py",
    "src/milai_lab/integrations/memory/amem.py",
    "src/milai_lab/integrations/memory/hindsight.py",
    "src/milai_lab/integrations/memory/mem0.py",
    "src/milai_lab/integrations/memory/simplemem.py",
)
INTEGRATION_FACADE_FILES = (
    "src/milai_lab/runners/mem0_native.py",
    "src/milai_lab/runners/simplemem_native.py",
)
ARTIFACT_IO_SOURCE_FILES = (
    "src/milai_lab/harness/artifact_io.py",
)
BENCHMARK_EXECUTION_SOURCE_FILES = (
    "src/milai_lab/harness/benchmark_execution.py",
)
PROVIDER_SOURCE_FILES = (
    "src/milai_lab/providers/__init__.py",
    "src/milai_lab/providers/chat_bridge.py",
    "src/milai_lab/providers/config.py",
    "src/milai_lab/providers/contextual_capacity.py",
    "src/milai_lab/providers/contextual_embeddings.py",
    "src/milai_lab/providers/contextual_vllm.py",
    "src/milai_lab/providers/embedding_capacity.py",
    "src/milai_lab/providers/functional_queue.py",
    "src/milai_lab/providers/generation_admission.py",
    "src/milai_lab/providers/image_capacity.py",
    "src/milai_lab/providers/laya_local.py",
    "src/milai_lab/providers/linear_local.py",
    "src/milai_lab/providers/merit_metered.py",
    "src/milai_lab/providers/reader_teacher_scoring.py",
    "src/milai_lab/providers/request_pipeline.py",
    "src/milai_lab/providers/langmem_chat.py",
)
METHOD_RECIPE_SOURCE_FILES = (
    "src/milai_lab/methods/langmem_recipe.py",
)
HARNESS_SOURCE_FILES = (
    "src/milai_lab/harness/__init__.py",
    "src/milai_lab/harness/artifact_io.py",
    "src/milai_lab/harness/artifacts.py",
    "src/milai_lab/harness/benchmark_execution.py",
    "src/milai_lab/harness/case_archive.py",
    "src/milai_lab/harness/contextual_artifacts.py",
    "src/milai_lab/harness/functional_faults.py",
    "src/milai_lab/harness/http_ownership.py",
    "src/milai_lab/harness/lease.py",
    "src/milai_lab/harness/memory_simulation.py",
    "src/milai_lab/harness/source_identity.py",
    "src/milai_lab/harness/weight_delta_archive.py",
)
BOUNDARY_SOURCE_FILES = (
    "src/milai_lab/boundary.py",
    "src/milai_lab/import_graph.py",
    "src/milai_lab/tools_boundary.py",
)
CANONICAL_PACKAGE_SOURCE_FILES = {
    "contracts": CONTRACT_SOURCE_FILES,
    "memory": MEMORY_SOURCE_FILES,
    "integrations": INTEGRATION_SOURCE_FILES,
    "providers": PROVIDER_SOURCE_FILES,
    "harness": HARNESS_SOURCE_FILES,
}
RUNNER_ORCHESTRATION_SOURCE_FILES = (
    "src/milai_lab/analysis/trace_accounting.py",
    "src/milai_lab/runners/writer_policy.py",
    "src/milai_lab/runners/langmem_application.py",
    "src/milai_lab/runners/local_state_attention.py",
)
REQUEST_SOURCE_FILES = (
    *HARNESS_SOURCE_FILES,
    *CONTRACT_SOURCE_FILES,
    *MEMORY_SOURCE_FILES,
    *MEMORY_FACADE_FILES,
    *INTEGRATION_SOURCE_FILES,
    *INTEGRATION_FACADE_FILES,
    *PROVIDER_SOURCE_FILES,
    *METHOD_RECIPE_SOURCE_FILES,
    *BOUNDARY_SOURCE_FILES,
    *RUNNER_ORCHESTRATION_SOURCE_FILES,
    "src/milai_lab/methods/request_context.py",
)
