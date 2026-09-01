"""
External service integrations for ClassSync backend.

This package provides integrations with:
- Google OAuth2 (authentication)
- Gmail API (email fetching)
- Google Calendar API (event management)
- AWS Bedrock (Strands Agent for classification)
"""

from backend.services.oauth_service import (
    get_authorization_url,
    exchange_code_for_tokens,
    refresh_access_token,
    get_valid_credentials,
    is_authenticated,
    revoke_tokens,
)

__all__ = [
    # OAuth
    "get_authorization_url",
    "exchange_code_for_tokens",
    "refresh_access_token",
    "get_valid_credentials",
    "is_authenticated",
    "revoke_tokens",
]
