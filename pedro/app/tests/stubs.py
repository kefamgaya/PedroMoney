import json
from dataclasses import dataclass, field


def _query_method(q: str) -> str:
    try:
        return json.loads(q).get("method", "")
    except Exception:
        return ""


def _query_attribute(q: str) -> str:
    try:
        return json.loads(q).get("attribute", "")
    except Exception:
        return ""


def _query_values(q: str) -> list:
    try:
        return json.loads(q).get("values", [])
    except Exception:
        return []


def _norm_date(v):
    if isinstance(v, str) and len(v) >= 10 and v[4] == "-" and v[7] == "-":
        return v[:10]
    return v


@dataclass
class StubDatabases:
    docs: dict[tuple[str, str], dict] = field(default_factory=dict)
    counter: int = 0
    last_queries: list | None = None

    def _key(self, collection_id: str, document_id: str) -> tuple[str, str]:
        return (collection_id, document_id)

    async def create_document(self, database_id, collection_id, document_id, data):
        self.counter += 1
        doc_id = document_id or f"doc_{self.counter}"
        doc = {"$id": doc_id, "$collectionId": collection_id, **data}
        self.docs[self._key(collection_id, doc_id)] = doc
        return doc

    async def get_document(self, database_id, collection_id, document_id):
        return self.docs[self._key(collection_id, document_id)]

    async def list_documents(self, database_id, collection_id, queries=None):
        self.last_queries = queries
        items = [d for (c, _), d in self.docs.items() if c == collection_id]
        for q in queries or []:
            method = _query_method(q)
            attribute = _query_attribute(q)
            values = _query_values(q)
            if method == "equal":
                items = [d for d in items if d.get(attribute) in values]
            elif method == "notEqual":
                items = [d for d in items if d.get(attribute) not in values]
            elif method == "lessThanEqual":
                items = [
                    d
                    for d in items
                    if d.get(attribute) is not None
                    and _norm_date(d.get(attribute)) <= _norm_date(values[0])
                ]
            elif method == "greaterThanEqual":
                items = [
                    d
                    for d in items
                    if d.get(attribute) is not None
                    and _norm_date(d.get(attribute)) >= _norm_date(values[0])
                ]
        return {"documents": items, "total": len(items)}

    async def update_document(self, database_id, collection_id, document_id, data):
        doc = self.docs[self._key(collection_id, document_id)]
        doc.update(data)
        return doc

    async def delete_document(self, database_id, collection_id, document_id):
        del self.docs[self._key(collection_id, document_id)]
