"""
ClassSync backend package.

The classification contract (prompt, schema, core tools) lives in
``app/ClassSyncAgent/classsync`` because AgentCore CodeZip packages only the
agent's ``codeLocation``, so the deployed agent must carry it. Rather than keep a
second copy here and let the two drift, the agent directory is added to the
import path and the backend imports the same modules the deployed agent uses.

That means a change to the classification contract cannot apply to only one of
them.
"""

from __future__ import annotations

import sys
from pathlib import Path

_AGENT_DIR = Path(__file__).resolve().parent.parent / "app" / "ClassSyncAgent"
if _AGENT_DIR.is_dir():
    path_entry = str(_AGENT_DIR)
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)
