// SPDX-License-Identifier: AGPL-3.0-only
import type { Batch } from "./api";
import type { MessageKey } from "./i18n";

export type AuthorizationReason = Extract<MessageKey, `corpus.reason.${string}`>;

export type AuthorizationEligibility = {
  enabled: boolean;
  /** Catalogue keys, shown in the page's language. */
  reasons: AuthorizationReason[];
};

const SHA256_PATTERN = /^[a-f0-9]{64}$/i;
const DUPLICATE_CONFLICTS = new Set(["DUPLICATE_CONFLICT", "CONFLICTING_DUPLICATE"]);

function isSha256(value: string | undefined): boolean {
  return !!value && SHA256_PATTERN.test(value);
}

function hasRequiredPolicyMetadata(batch: Batch): boolean {
  return batch.parser_policy === "TEXT_FIRST_PYPDF"
    && batch.embedding_policy === "KEYWORD_ONLY"
    && batch.ocr_policy === "DISABLED"
    && batch.cloud_model_policy === "DISABLED"
    && (batch.source_modification_policy === "DISABLED" || batch.source_modification_prohibition === true)
    && !!batch.database_target
    && batch.database_target !== batch.operational_database
    && batch.database_target !== "pados_local_runtime";
}

function backendAllows(batch: Batch, action: string): boolean {
  if (!batch.allowed_actions) return true;
  const actions = new Set(batch.allowed_actions.map((item) => item.toUpperCase()));
  return actions.has(action);
}

export function getAuthorizationEligibility(batch: Batch, mutationPending = false): AuthorizationEligibility {
  const reasons: AuthorizationReason[] = [];
  const selectedFiles = batch.selected_files || Object.keys(batch.selected_file_hashes || {});
  const selectedHashCount = Object.keys(batch.selected_file_hashes || {}).length;
  const selectedFileSet = new Set(selectedFiles);
  const selectedMetadata = (batch.files || []).filter((file) => selectedFileSet.has(file.relative_path));

  if (batch.status !== "PENDING_HUMAN_AUTHORIZATION") reasons.push("corpus.reason.reviewIncomplete");
  if (!selectedFiles.length || selectedHashCount !== selectedFiles.length) reasons.push("corpus.reason.selectionIncomplete");
  if (!selectedMetadata.length || selectedMetadata.length !== selectedFiles.length) reasons.push("corpus.reason.metadataIncomplete");
  if (selectedMetadata.some((file) => file.readability !== "READABLE")) reasons.push("corpus.reason.unreadable");
  if (selectedMetadata.some((file) => file.quarantined || file.readability === "QUARANTINED")) reasons.push("corpus.reason.quarantined");
  if (selectedMetadata.some((file) => file.requires_ocr || file.ocr_status === "OCR_REQUIRED")) reasons.push("corpus.reason.ocrRequired");
  if (selectedMetadata.some((file) => DUPLICATE_CONFLICTS.has(file.duplicate_status))) reasons.push("corpus.reason.duplicateConflict");
  if (!isSha256(batch.manifest_sha256)) reasons.push("corpus.reason.manifest");
  if (!batch.project_id) reasons.push("corpus.reason.project");
  if (!hasRequiredPolicyMetadata(batch)) reasons.push("corpus.reason.policy");
  if (batch.source_modification_prohibition === false) reasons.push("corpus.reason.sourceModification");
  if (!backendAllows(batch, "AUTHORIZE")) reasons.push("corpus.reason.backendAuthorize");
  if (!backendAllows(batch, "AUTHORIZE_AND_INGEST")) reasons.push("corpus.reason.backendAuthorizeIngest");
  if (mutationPending) reasons.push("corpus.reason.pending");

  return { enabled: reasons.length === 0, reasons };
}
