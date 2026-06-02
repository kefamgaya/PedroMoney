"""Tests for the Appwrite SDK compat shim.

Verifies that the Document.with_data patch fills in $sequence (and any
other fields the 1.7.x server omits) so Document.model_validate succeeds
against legacy server responses.
"""

from __future__ import annotations

import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from appwrite.models.document import Document  # noqa: E402  (compat patch applied)
from appwrite.models.document_list import DocumentList  # noqa: E402

# Importing compat applies the patch as a side effect.
import pedro.app.appwrite.compat  # noqa: F401, E402


def test_with_data_fills_in_missing_sequence() -> None:
    """A 1.7.x server response missing $sequence should still parse."""
    legacy_response = {
        "$id": "doc1",
        "$collectionId": "scheduled_messages",
        "$databaseId": "pedro_prod",
        "$createdAt": "2026-06-02T00:00:00.000Z",
        "$updatedAt": "2026-06-02T00:00:00.000Z",
        "$permissions": [],
        "kind": "random_checkin",
        "status": "pending",
    }
    doc = Document.with_data(legacy_response)
    assert doc.id == "doc1"
    d = doc.to_dict()
    assert "$sequence" in d


def test_with_data_preserves_explicit_sequence() -> None:
    response = {
        "$id": "doc2",
        "$sequence": "42",
        "$collectionId": "scheduled_messages",
        "$databaseId": "pedro_prod",
        "$createdAt": "2026-06-02T00:00:00.000Z",
        "$updatedAt": "2026-06-02T00:00:00.000Z",
        "$permissions": [],
    }
    doc = Document.with_data(response)
    d = doc.to_dict()
    assert d["$sequence"] == "42"


def test_parse_response_returns_raw_dict() -> None:
    """Databases._parse_response should return the raw dict, not a model."""
    from appwrite.services.databases import Databases

    raw = {"total": 0, "documents": []}
    out = Databases._parse_response(None, raw, model=Document)
    assert out is raw


def test_document_list_with_data_fills_missing_sequence_in_rows() -> None:
    legacy_response = {
        "total": 1,
        "documents": [
            {
                "$id": "doc1",
                "$collectionId": "categories",
                "$databaseId": "pedro_prod",
                "$createdAt": "2026-06-02T00:00:00.000Z",
                "$updatedAt": "2026-06-02T00:00:00.000Z",
                "$permissions": [],
                "slug": "food",
            }
        ],
    }
    out = DocumentList.with_data(legacy_response)
    assert out.total == 1
    assert len(out.documents) == 1
    assert out.documents[0].id == "doc1"


def test_to_dict_flattens_nested_document_data() -> None:
    from pedro.app.appwrite.repositories import _to_dict

    legacy_response = {
        "$id": "doc1",
        "$collectionId": "categories",
        "$databaseId": "pedro_prod",
        "$createdAt": "2026-06-02T00:00:00.000Z",
        "$updatedAt": "2026-06-02T00:00:00.000Z",
        "$permissions": [],
        "slug": "food",
        "label": "Food",
    }
    doc = Document.with_data(legacy_response)
    out = _to_dict(doc)
    assert out["slug"] == "food"
    assert out["label"] == "Food"


def test_patch_is_idempotent() -> None:
    """Re-importing compat must not stack patches."""
    import pedro.app.appwrite.compat as c

    c.patch_document_with_data()
    c.patch_document_with_data()
    c.patch_document_list_with_data()
    c.patch_document_list_with_data()
    assert Document._pedro_doc_patched is True
