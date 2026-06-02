"""Appwrite SDK compatibility shim for legacy (1.7.x) servers.

The 1.9.5 Python SDK wraps every response in strict Pydantic models
that require fields like `bytesMax` / `bytesUsed` on `Collection`. A
1.7.x server doesn't return those fields, so every call raises
`AppwriteException: Unable to parse response into Collection...`.

Pedro's code already normalizes raw dicts via `_to_dict` and
`_extract_docs`, so we never need the typed models — only the raw
payload. This module monkey-patches `Databases._parse_response` to
return the raw dict when a model is requested, leaving non-dict
inputs untouched.

Importing this module applies the patch as a side effect, so any
caller that does `import pedro.app.appwrite.compat` (directly or
indirectly) gets the lenient behavior.
"""

from __future__ import annotations

from typing import Any

from appwrite.services.databases import Databases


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


patch_databases_parse_response()


__all__ = ["patch_databases_parse_response"]
