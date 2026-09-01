"""
Re-export of the classification system prompt.

The prompt itself lives in ``app/ClassSyncAgent/classsync/prompts.py`` so the
deployed agent carries it inside its CodeZip bundle. Importing it here means the
locally-run agent and the deployed agent are driven by byte-identical
instructions — if they diverged, local testing would stop predicting production
behaviour.
"""

from classsync.prompts import CLASSIFICATION_SYSTEM_PROMPT

__all__ = ["CLASSIFICATION_SYSTEM_PROMPT"]
