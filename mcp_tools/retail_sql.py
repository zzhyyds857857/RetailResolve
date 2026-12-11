"""The two database expressions needed by shared event queries."""


def event_json_text(connection, key):
    from_sqlite = not hasattr(connection, "raw")
    if key not in {"turn", "web_attempt_id"}:
        raise ValueError("Unsupported retail event field")
    if from_sqlite:
        return f"json_extract(payload_json, '$.{key}')"
    return f"(payload_json::jsonb ->> '{key}')"
