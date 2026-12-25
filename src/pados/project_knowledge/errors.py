# SPDX-License-Identifier: AGPL-3.0-only
"""The closed error codes of project knowledge. No code, message or log line carries file content or another project's data."""
from __future__ import annotations

from types import MappingProxyType
from typing import Final

# code -> (HTTP status, a later identical attempt may succeed)
CODES: Final = MappingProxyType({
    # not configured
    "KNOWLEDGE_NOT_CONFIGURED": (503, False),
    "KNOWLEDGE_UNAVAILABLE": (503, True),
    # requests
    "KNOWLEDGE_NOT_FOUND": (404, False),
    "KNOWLEDGE_PROJECT_NOT_FOUND": (404, False),
    "KNOWLEDGE_REQUEST_INVALID": (422, False),
    "KNOWLEDGE_QUERY_EMPTY": (422, False),
    "KNOWLEDGE_CONFIRMATION_REQUIRED": (409, False),
    "KNOWLEDGE_PREVIEW_STALE": (409, False),
    "KNOWLEDGE_DOCUMENT_BUSY": (409, True),
    "KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT": (409, False),
    "KNOWLEDGE_CLASSIFICATION_CONFLICT": (409, False),
    "KNOWLEDGE_CLASSIFICATION_LOWERING": (409, False),
    "KNOWLEDGE_BELONGS_TO_OTHER_PROJECT": (409, False),
    "KNOWLEDGE_REFERENCES_UNKNOWN": (503, True),
    "KNOWLEDGE_RELATIONSHIP_EXISTS": (409, False),
    "KNOWLEDGE_RELATIONSHIP_DECIDED": (409, False),
    "KNOWLEDGE_JOB_NOT_RETRYABLE": (409, False),
    "KNOWLEDGE_JOB_NOT_CANCELLABLE": (409, False),
    "KNOWLEDGE_QUEUE_FULL": (429, True),
    "KNOWLEDGE_STAGING_FULL": (429, True),
    # files
    "KNOWLEDGE_FILE_NAME_INVALID": (422, False),
    "KNOWLEDGE_FILE_EMPTY": (422, False),
    "KNOWLEDGE_FILE_TOO_LARGE": (413, False),
    "KNOWLEDGE_FORMAT_UNSUPPORTED": (415, False),
    "KNOWLEDGE_CONTENT_MISMATCH": (415, False),
    "KNOWLEDGE_DWG_NOT_READ": (415, False),
    "KNOWLEDGE_STEP_NOT_READ": (415, False),
    "KNOWLEDGE_DRAWING_TOO_COMPLEX": (422, False),
    "KNOWLEDGE_ALREADY_IN_PROJECT": (409, False),
    "KNOWLEDGE_FILE_HIDDEN": (422, False),
    "KNOWLEDGE_FOLDER_NAME_INVALID": (422, False),
    "KNOWLEDGE_FOLDER_EMPTY": (422, False),
    "KNOWLEDGE_FOLDER_TOO_LARGE": (422, False),
    "KNOWLEDGE_ORIGINAL_NOT_KEPT": (404, False),
    "KNOWLEDGE_ENCODING_UNSUPPORTED": (422, False),
    "KNOWLEDGE_FILE_MALFORMED": (422, False),
    "KNOWLEDGE_XML_REFUSED": (422, False),
    "KNOWLEDGE_EXPANSION_LIMIT": (422, False),
    "KNOWLEDGE_NO_TEXT": (422, False),
    "KNOWLEDGE_PAGES_EMPTY": (422, False),
    "KNOWLEDGE_PAGE_FONTS_MISSING": (422, True),  # after installing the font
    "KNOWLEDGE_PDF_ENCRYPTED": (422, False),
    "KNOWLEDGE_MALWARE_FOUND": (422, False),
    "KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE": (503, True),
    "KNOWLEDGE_STAGED_FILE_MISSING": (409, False),
    # processing
    "KNOWLEDGE_PARSE_TIMEOUT": (503, True),
    "KNOWLEDGE_PARSE_RESOURCE_LIMIT": (503, True),
    "KNOWLEDGE_PARSE_BUSY": (503, True),
    "KNOWLEDGE_ISOLATION_UNAVAILABLE": (503, True),
    "KNOWLEDGE_RUNS_AS_ADMINISTRATOR": (503, True),  # after PADOS was started normally
    "KNOWLEDGE_DESKTOP_UNAVAILABLE": (503, True),  # after signing out of Windows and in again
    "KNOWLEDGE_LINUX_BOUNDARY_MISSING": (503, True),  # after a start with a kernel that has Landlock and seccomp
    "KNOWLEDGE_DISK_FULL": (503, True),  # after making room
    "KNOWLEDGE_OCR_TOO_LONG": (422, True),  # after raising the limit
    "KNOWLEDGE_INTERRUPTED": (503, True),
    "KNOWLEDGE_PROCESSING_FAILED": (500, True),
    "KNOWLEDGE_CONTENT_CHANGED": (503, True),
    "KNOWLEDGE_FILE_CHANGED": (409, False),
    # the tools of the capability packs (tools.py): retryable, because the installation can be repaired
    "KNOWLEDGE_TOOLS_NOT_INSTALLED": (503, True),
    "KNOWLEDGE_TOOLS_REFUSED": (503, True),
    # OCR: retryable, because the person can install or configure the engine and try the same file again
    "OCR_ENGINE_NOT_INSTALLED": (503, True),
    "OCR_RASTER_ENGINE_NOT_INSTALLED": (503, True),
    "OCR_LANGUAGE_NOT_INSTALLED": (503, True),
    "OCR_FAILED": (422, True),
})
# A new attempt is made automatically only for these; OCR and tool codes need the person to change something first.
AUTOMATIC_RETRY: Final = frozenset({
    "KNOWLEDGE_PARSE_TIMEOUT", "KNOWLEDGE_PARSE_RESOURCE_LIMIT", "KNOWLEDGE_PARSE_BUSY", "KNOWLEDGE_UNAVAILABLE",
    "KNOWLEDGE_ISOLATION_UNAVAILABLE", "KNOWLEDGE_CONTENT_CHANGED", "KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE"})


class KnowledgeError(RuntimeError):
    def __init__(self, code: str, *, document_id: str | None = None) -> None:
        super().__init__(code)
        self.code = code if code in CODES else "KNOWLEDGE_PROCESSING_FAILED"
        self.status, self.retryable = CODES[self.code]
        self.document_id = document_id  # only ever a document of the asking project
