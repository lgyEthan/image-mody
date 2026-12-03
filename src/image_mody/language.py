"""Interface language shared by the window and spawned processing workers."""

from __future__ import annotations

import os

_ENV = "IMAGE_MODY_LANGUAGE"


def current_language() -> str:
    return "en" if os.environ.get(_ENV) == "en" else "ko"


def set_language(language: str) -> None:
    os.environ[_ENV] = "en" if language == "en" else "ko"


def tr(message: str, *values: object) -> str:
    if current_language() == "en":
        from .strings_en import MESSAGES

        message = MESSAGES.get(message, message)
    return message.format(*values) if values else message
