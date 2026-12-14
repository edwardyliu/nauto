"""The minimal environment given to browser processes and script hosts.

Browsers inherit nothing from this process but what they need to run (paths, locale,
display, temporary directories and platform essentials), so tokens, passwords and keys
in environment variables never reach them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

__all__ = ["scrubbed_environment"]

_ENV_ALLOW: Final = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
        "FONTCONFIG_PATH",
        "FONTCONFIG_FILE",
        # Windows essentials
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "USERNAME",
        "USERDOMAIN",
        "COMPUTERNAME",
    }
)
_ENV_PREFIXES: Final = ("LC_", "XDG_", "PLAYWRIGHT_")


def scrubbed_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The minimal environment handed to browser processes (no secrets, tokens, keys)."""
    source = os.environ if environ is None else environ
    return {
        key: value
        for key, value in source.items()
        if key.upper() in _ENV_ALLOW or key.upper().startswith(_ENV_PREFIXES)
    }
