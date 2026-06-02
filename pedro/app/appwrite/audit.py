import json
from datetime import datetime, timezone
from typing import Any

from appwrite.id import ID
from appwrite.services.databases import Databases

from pedro.app.appwrite.ids import COLLECTION_AUDIT_LOGS
from pedro.app.logging_config import get_logger

log = get_logger("pedro.audit")


async def log_mutation(
    databases: Databases,
    database_id: str,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    changes: dict[str, Any] | None = None,
    actor: str = "pedro-bot",
) -> dict[str, Any]:
    doc = await databases.create_document(
        database_id=database_id,
        collection_id=COLLECTION_AUDIT_LOGS,
        document_id=ID.unique(),
        data={
            "entityType": entity_type,
            "entityId": entity_id,
            "action": action,
            "changes": json.dumps(changes or {}),
            "actor": actor,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        },
    )
    log.info(
        "audit_logged",
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
    )
    return doc
