"""Who can replace a file on Windows.

Freefall runs the user's own Codex CLI and hands it the screen, so it first
makes sure nobody but this user, an administrator or Windows itself could have
swapped the program. On macOS and Linux that is the file's owner and mode
(providers/chatgpt.py); Windows keeps it in the security descriptor, read here
through pywin32, which Freefall already ships on Windows.

Fails closed: a descriptor that cannot be read, a missing access list (Windows
reads that as "everyone, full control") or an entry of an unknown kind means
the file is not trusted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# Rights that let someone change, replace or take over a file or folder:
# write data / add file, append / add folder, delete child, delete, change
# permissions, take ownership, generic write, generic all.
WRITE_RIGHTS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000
ALLOW = 0  # ACCESS_ALLOWED_ACE_TYPE
DENY = 1  # ACCESS_DENIED_ACE_TYPE
ALLOW_OBJECT, DENY_OBJECT, ALLOW_CALLBACK, DENY_CALLBACK = 5, 6, 9, 10
INHERIT_ONLY = 0x8  # the entry is for files made later, not for this one
OWNER_AND_DACL = 0x1 | 0x4

# Accounts that can already do anything here.
TRUSTED_SIDS = frozenset(
    {
        "S-1-5-18",  # SYSTEM
        "S-1-5-32-544",  # Administrators
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
        "S-1-3-4",  # OWNER RIGHTS: the owner, checked on its own
    }
)


def _modules() -> tuple[Any, Any, Any] | None:
    try:
        import win32api
        import win32security
        import win32con
    except ImportError:
        return None
    return win32api, win32security, win32con


def available() -> bool:
    return _modules() is not None


def current_user_sid() -> str | None:
    mods = _modules()
    if mods is None:
        return None
    win32api, win32security, win32con = mods
    try:
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        return win32security.ConvertSidToStringSid(sid)
    except Exception:
        return None


def judge(owner: str, entries: list[tuple[int, int, int, str]] | None, me: str) -> bool:
    """The decision, on plain values: `entries` are (type, flags, mask, sid)."""
    trusted = TRUSTED_SIDS | {me}
    if owner not in trusted or entries is None:
        return False
    for kind, flags, mask, sid in entries:
        if flags & INHERIT_ONLY or kind in (DENY, DENY_OBJECT, DENY_CALLBACK):
            continue
        if kind not in (ALLOW, ALLOW_OBJECT, ALLOW_CALLBACK):
            return False
        if mask & WRITE_RIGHTS and sid not in trusted:
            return False
    return True


def only_trusted_can_write(path: str | Path) -> bool:
    """True when `path` is owned by this user, an administrator or Windows,
    and nobody else may write to it, delete it or change who can."""
    mods = _modules()
    me = current_user_sid()
    if mods is None or me is None:
        return False
    _, win32security, _ = mods
    try:
        sd = win32security.GetFileSecurity(str(path), OWNER_AND_DACL)
        owner = win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
        dacl = sd.GetSecurityDescriptorDacl()
        if dacl is None:
            return False
        entries = []
        for i in range(dacl.GetAceCount()):
            ace = dacl.GetAce(i)
            # ((type, flags), mask, sid), or with two GUIDs before the sid for object entries.
            entries.append((ace[0][0], ace[0][1], ace[1] & 0xFFFFFFFF, win32security.ConvertSidToStringSid(ace[-1])))
    except Exception:
        return False
    return judge(owner, entries, me)
