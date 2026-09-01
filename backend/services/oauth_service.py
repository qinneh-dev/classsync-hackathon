"""
Google OAuth 2.0 for Gmail and Calendar.

Two fixes worth noting:

* ``OAuthTokens.email`` is now actually populated. Route handlers read it to show
  which mailbox is connected, but nothing ever set it, so the UI always showed
  a blank account.
* ``is_authenticated()`` is cached for a short window. It used to call
  ``get_valid_credentials()``, which can perform a network token refresh, and the
  UI polls ``/api/auth/status``, so a background poll could trigger a refresh on
  every tick.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from backend import config
from backend.models.schemas import OAuthTokens
from backend.storage import token_store

logger = logging.getLogger(__name__)

# Keeps the in-progress Flow alive between URL generation and token exchange.
_pending_flow: Optional[Flow] = None

# Short-lived cache for the authentication check.
_auth_cache: tuple[float, bool] = (0.0, False)
_AUTH_CACHE_TTL = 20.0


def _invalidate_auth_cache() -> None:
    global _auth_cache
    _auth_cache = (0.0, False)


def _make_flow() -> Flow:
    flow = Flow.from_client_secrets_file(
        str(config.CLIENT_SECRET_PATH),
        scopes=config.GOOGLE_SCOPES,
        redirect_uri=config.OAUTH_REDIRECT_URI,
    )
    # PKCE is optional for a confidential client, and disabling it means a server
    # restart between consent and callback cannot orphan the flow.
    flow.code_verifier = None
    flow.autogenerate_code_verifier = False
    return flow


def get_authorization_url() -> str:
    """Build the Google consent URL.

    Raises:
        FileNotFoundError: client_secret.json missing.
        ValueError: client_secret.json unreadable or malformed.
    """
    if not config.CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError(
            f"Missing client_secret.json at {config.CLIENT_SECRET_PATH}. "
            "Download it from Google Cloud Console -> APIs & Services -> Credentials."
        )

    try:
        flow = _make_flow()
        url, _ = flow.authorization_url(
            access_type="offline",
            prompt="consent",
            include_granted_scopes="true",
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not build authorization URL: %s", exc)
        raise ValueError(f"Invalid client_secret.json: {exc}") from exc

    global _pending_flow
    _pending_flow = flow
    logger.info("Generated OAuth URL with %d scopes", len(config.GOOGLE_SCOPES))
    return url


def exchange_code_for_tokens(auth_code: str) -> OAuthTokens:
    """Exchange an authorization code for tokens and persist them."""
    global _pending_flow
    flow = _pending_flow or _make_flow()
    _pending_flow = None

    try:
        flow.fetch_token(code=auth_code)
    except Exception as exc:  # noqa: BLE001
        logger.error("Token exchange failed: %s", exc)
        raise ValueError(f"Authorization code exchange failed: {exc}") from exc

    tokens = _to_tokens(flow.credentials)
    tokens.email = _lookup_email(flow.credentials)
    token_store.save_tokens(tokens)
    _invalidate_auth_cache()
    logger.info("Authenticated as %s", tokens.email or "unknown account")
    return tokens


def _lookup_email(credentials: Credentials) -> Optional[str]:
    """Resolve the account address from the userinfo endpoint.

    Best-effort: a missing address is cosmetic and must not fail the sign-in.
    """
    try:
        response = requests.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {credentials.token}"},
            timeout=10,
        )
        if response.ok:
            return response.json().get("email")
        logger.debug("userinfo returned %s", response.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not resolve account email: %s", exc)
    return None


def refresh_access_token() -> Optional[OAuthTokens]:
    """Refresh the access token using the stored refresh token."""
    stored = token_store.load_tokens()
    if not stored:
        return None
    if not stored.refresh_token:
        logger.error("No refresh token stored; re-authentication required")
        return None

    try:
        credentials = _to_credentials(stored)
        credentials.refresh(Request())
    except Exception as exc:  # noqa: BLE001
        logger.error("Token refresh failed: %s", exc)
        return None

    refreshed = _to_tokens(credentials)
    # Google omits the refresh token on re-issue; keep the one we already have.
    refreshed.refresh_token = refreshed.refresh_token or stored.refresh_token
    refreshed.email = stored.email or _lookup_email(credentials)
    token_store.save_tokens(refreshed)
    _invalidate_auth_cache()
    logger.info("Access token refreshed")
    return refreshed


def get_valid_credentials() -> Optional[Credentials]:
    """Usable Google credentials, refreshing when expired or close to it."""
    stored = token_store.load_tokens()
    if not stored:
        return None

    credentials = _to_credentials(stored)
    if credentials.expired or _expiring_soon(credentials):
        refreshed = refresh_access_token()
        if not refreshed:
            return None
        credentials = _to_credentials(refreshed)
    return credentials


def is_authenticated() -> bool:
    """Whether Google is connected, cached briefly to avoid refresh storms."""
    global _auth_cache
    cached_at, cached_value = _auth_cache
    now = time.monotonic()
    if now - cached_at < _AUTH_CACHE_TTL:
        return cached_value
    value = get_valid_credentials() is not None
    _auth_cache = (now, value)
    return value


def get_account_email() -> Optional[str]:
    """Connected account address, from local storage only."""
    stored = token_store.load_tokens()
    return stored.email if stored else None


def revoke_tokens() -> None:
    """Revoke with Google and delete locally. Local deletion always happens."""
    stored = token_store.load_tokens()
    if not stored:
        return
    try:
        response = requests.post(
            "https://oauth2.googleapis.com/revoke",
            params={"token": stored.refresh_token or stored.access_token},
            headers={"content-type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        if not response.ok:
            logger.warning("Revocation returned %s", response.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Revocation call failed (token may already be invalid): %s", exc)
    finally:
        token_store.delete_tokens()
        _invalidate_auth_cache()
        logger.info("Local tokens deleted")


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------


def _to_tokens(credentials: Credentials) -> OAuthTokens:
    return OAuthTokens(
        access_token=credentials.token,
        refresh_token=credentials.refresh_token,
        token_uri=credentials.token_uri,
        client_id=credentials.client_id,
        client_secret=credentials.client_secret,
        scopes=list(credentials.scopes or []),
        expiry=credentials.expiry,
    )


def _to_credentials(tokens: OAuthTokens) -> Credentials:
    return Credentials(
        token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        token_uri=tokens.token_uri,
        client_id=tokens.client_id,
        client_secret=tokens.client_secret,
        scopes=tokens.scopes,
        expiry=tokens.expiry,
    )


def _expiring_soon(credentials: Credentials, threshold_minutes: int = 5) -> bool:
    if not credentials.expiry:
        return False
    expiry = credentials.expiry
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry - datetime.now(timezone.utc) < timedelta(minutes=threshold_minutes)
