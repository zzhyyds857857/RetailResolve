"""Validate the existing preference and entity lists before storage or prompt use."""

import json
from typing import Any


class InvalidProfile(ValueError):
    """The returned document is not a supported profile."""


MAX_PROFILE_BYTES = 16_384
MAX_PREFERENCES = 20
MAX_ENTITY_GROUPS = 10
MAX_ENTITIES_PER_GROUP = 20
MAX_LABEL_CHARS = 200
MAX_GROUP_CHARS = 80


def _object_without_duplicates(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidProfile("duplicate profile keys")
    return result


def _label(value, limit):
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        return False
    value.encode("utf-8")
    return True


def _labels(values, limit):
    return (isinstance(values, list) and len(values) <= limit
            and all(_label(value, MAX_LABEL_CHARS) for value in values))


def _check_document_size(text: str) -> None:
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_PROFILE_BYTES:
        raise InvalidProfile("invalid profile document size or type")


def serialize_profile(profile: dict[str, Any]) -> str:
    """Encode an already validated profile in the exact form sent to Chroma."""
    text = json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
    _check_document_size(text)
    return text


def parse_profile(text: str) -> dict[str, Any]:
    try:
        _check_document_size(text)
        profile = json.loads(text, object_pairs_hook=_object_without_duplicates)
        if not isinstance(profile, dict) or profile.keys() != {"preferences", "entities"}:
            raise InvalidProfile("profile must contain preferences and entities")
        if not _labels(profile["preferences"], MAX_PREFERENCES):
            raise InvalidProfile("invalid profile preferences")
        entities = profile["entities"]
        if (not isinstance(entities, dict) or len(entities) > MAX_ENTITY_GROUPS
                or not all(_label(group, MAX_GROUP_CHARS) and _labels(items, MAX_ENTITIES_PER_GROUP)
                           for group, items in entities.items())):
            raise InvalidProfile("invalid profile entities")
    except (json.JSONDecodeError, RecursionError, UnicodeError) as ex:
        raise InvalidProfile("invalid profile JSON") from ex
    return profile
