"""Backwards-compatible re-export shim for ``meetcute_core.dialogue_codec``."""
from __future__ import annotations

from meetcute_core.dialogue_codec import *  # noqa: F401, F403
from meetcute_core.dialogue_codec import __all__ as _CORE_ALL

__all__ = list(_CORE_ALL)
