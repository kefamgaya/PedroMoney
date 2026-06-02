"""Appwrite SDK compatibility shim for legacy (1.7.x) servers.

The 1.9.5 Python SDK wraps every response in strict Pydantic models
that require fields like `bytesMax` / `bytesUsed` on `Collection` and
`$sequence` on `Document`. A 1.7.x server doesn't return those fields,
so every call raises `AppwriteException: Unable to parse response into
Collection...` or `pydantic.ValidationError: $sequence Field required`.

Pedro's code already normalizes raw dicts via `_to_dict` and
`_extract_docs`, so we never need the typed models — only the raw
payload. This module monkey-patches:

  1. ``Databases._parse_response`` — return the raw dict when a model
     is requested, leaving non-dict inputs untouched.
  2. ``Document.with_data`` — fill in sensible defaults for server-side
     fields the 1.7.x server omits (currently ``$sequence``).

Importing this module applies both patches as a side effect, so any
caller that does ``import pedro.app.appwrite.compat`` (directly or
indirectly) gets the lenient behavior.
"""

from __future__ import annotations

from typing import Any

from appwrite.services.databases import Databases


# Fields the Appwrite 1.7.x server omits from document responses. The
# SDK 20.0.0 Document model requires them, so we fill in placeholders
# before validation. Values are cosmetic — Pedro never reads them.
_LEGACY_DOCUMENT_DEFAULTS: dict[str, Any] = {
    "$sequence": "0",
}


def patch_databases_parse_response() -> None:
    if getattr(Databases, "_pedro_parse_patched", False):
        return
    original = Databases.__dict__.get("_parse_response")

    def _parse_response(self, response: Any, model: Any = None) -> Any:  # type: ignore[no-untyped-def]
        if isinstance(response, dict) and model is not None:
            return response
        if original is not None:
            return original(self, response, model)
        return response

    Databases._parse_response = _parse_response  # type: ignore[assignment]
    Databases._pedro_parse_patched = True  # type: ignore[attr-defined]


def patch_document_with_data() -> None:
    """Fill in placeholder defaults for server-side fields the 1.7.x
    Appwrite server omits, so ``Document.model_validate`` succeeds."""
    from appwrite.models.document import Document

    if getattr(Document, "_pedro_doc_patched", False):
        return
    original = Document.__dict__.get("with_data")
    if original is None:
        return
    original_func = getattr(original, "__func__", original)

    def with_data(cls, data: Any, model_type: Any = dict) -> Any:  # type: ignore[no-untyped-def]
        if isinstance(data, dict):
            patched = dict(data)
            for key, default in _LEGACY_DOCUMENT_DEFAULTS.items():
                patched.setdefault(key, default)
            return original_func(cls, patched, model_type)
        return original_func(cls, data, model_type)

    Document.with_data = classmethod(with_data)  # type: ignore[assignment]
    Document._pedro_doc_patched = True  # type: ignore[attr-defined]


def patch_document_list_with_data() -> None:
    """Fill in placeholder defaults for nested document rows in list responses."""
    from appwrite.models.document_list import DocumentList

    if getattr(DocumentList, "_pedro_doc_list_patched", False):
        return
    original = DocumentList.__dict__.get("with_data")
    if original is None:
        return
    original_func = getattr(original, "__func__", original)

    def with_data(cls, data: Any, model_type: Any = dict) -> Any:  # type: ignore[no-untyped-def]
        if isinstance(data, dict) and isinstance(data.get("documents"), list):
            patched = dict(data)
            patched["documents"] = [
                _patch_legacy_document_defaults(row) if isinstance(row, dict) else row
                for row in data["documents"]
            ]
            return original_func(cls, patched, model_type)
        return original_func(cls, data, model_type)

    DocumentList.with_data = classmethod(with_data)  # type: ignore[assignment]
    DocumentList._pedro_doc_list_patched = True  # type: ignore[attr-defined]


def _patch_legacy_document_defaults(data: dict[str, Any]) -> dict[str, Any]:
    patched = dict(data)
    for key, default in _LEGACY_DOCUMENT_DEFAULTS.items():
        patched.setdefault(key, default)
    return patched


patch_databases_parse_response()
patch_document_with_data()
patch_document_list_with_data()


__all__ = [
    "patch_databases_parse_response",
    "patch_document_with_data",
    "patch_document_list_with_data",
]
