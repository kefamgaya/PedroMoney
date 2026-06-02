from __future__ import annotations

from contextvars import ContextVar, Token

_current_update_id: ContextVar[str | None] = ContextVar("current_update_id", default=None)


def set_current_update_id(update_id: str | None) -> Token[str | None]:
    return _current_update_id.set(update_id)


def reset_current_update_id(token: Token[str | None]) -> None:
    _current_update_id.reset(token)


def get_current_update_id() -> str | None:
    return _current_update_id.get()


__all__ = [
    "get_current_update_id",
    "reset_current_update_id",
    "set_current_update_id",
]
