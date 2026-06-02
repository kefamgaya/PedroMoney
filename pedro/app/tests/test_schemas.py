from pedro.app.appwrite.ids import ALL_COLLECTIONS
from pedro.app.appwrite.schemas import Attribute, Index, SCHEMAS


def test_all_collections_have_schema() -> None:
    schema_ids = {s.id for s in SCHEMAS}
    assert schema_ids == set(ALL_COLLECTIONS)
    assert len(SCHEMAS) == 13


def test_each_collection_has_attributes() -> None:
    for schema in SCHEMAS:
        assert schema.attributes, f"{schema.id} has no attributes"
        assert schema.indexes, f"{schema.id} has no indexes"


def test_index_attributes_exist_on_collection() -> None:
    for schema in SCHEMAS:
        attr_keys = {a.key for a in schema.attributes}
        for idx in schema.indexes:
            for a in idx.attributes:
                assert a in attr_keys, f"{schema.id}.{idx.key} refs missing attr {a}"


def test_attribute_types_known() -> None:
    allowed = {"string", "integer", "float", "boolean", "datetime"}
    for schema in SCHEMAS:
        for a in schema.attributes:
            assert a.type in allowed, f"{schema.id}.{a.key} has unknown type {a.type}"


def test_index_types_known() -> None:
    allowed = {"key", "unique", "fulltext"}
    for schema in SCHEMAS:
        for i in schema.indexes:
            assert i.type in allowed, f"{schema.id}.{i.key} has unknown index type {i.type}"


def test_string_attributes_have_size() -> None:
    for schema in SCHEMAS:
        for a in schema.attributes:
            if a.type == "string":
                assert a.size is not None and a.size > 0, (
                    f"{schema.id}.{a.key} missing size"
                )


def test_settings_key_has_default() -> None:
    for schema in SCHEMAS:
        if schema.id == "settings":
            for a in schema.attributes:
                if a.key == "key":
                    assert a.default == "default"
                    return
    raise AssertionError("settings.key not found")


def test_no_required_attribute_has_default() -> None:
    """Appwrite 1.7.x rejects `required=True` together with a default value."""
    for schema in SCHEMAS:
        for a in schema.attributes:
            if a.required and a.default is not None:
                raise AssertionError(
                    f"{schema.id}.{a.key} is required and has default={a.default!r}"
                )
