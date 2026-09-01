"""
Secure encrypted storage for OAuth tokens.

This module provides functions to save, load, and delete OAuth tokens with
Fernet symmetric encryption. Tokens are stored as encrypted JSON files on disk.
"""

import json
import logging
import os
import platform
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
import base64

from backend.config import TOKEN_FILE_PATH
from backend.models.schemas import OAuthTokens

logger = logging.getLogger(__name__)


def _get_encryption_key() -> bytes:
    """
    Generate or retrieve the Fernet encryption key.

    If CLASSSYNC_ENCRYPTION_KEY environment variable is set, use it directly.
    Otherwise, derive a key from the machine hostname and a fixed salt for
    local development.

    Returns:
        bytes: A valid Fernet key (32 bytes, base64-encoded).

    Raises:
        ValueError: If the key derivation fails.
    """
    # Try to use environment variable first
    env_key = os.environ.get("CLASSSYNC_ENCRYPTION_KEY")
    if env_key:
        try:
            # Validate that it's a valid Fernet key
            Fernet(env_key.encode() if isinstance(env_key, str) else env_key)
            return env_key.encode() if isinstance(env_key, str) else env_key
        except Exception as e:
            logger.error(f"Invalid CLASSSYNC_ENCRYPTION_KEY: {e}")
            raise ValueError("Invalid encryption key in environment variable") from e

    # For local development: derive key from machine hostname + fixed salt
    # This ensures the same key on the same machine across restarts
    try:
        machine_id = platform.node()  # Get machine hostname
        salt = b"ClassSync_Local_Dev_Salt_v1"  # Fixed salt for consistency

        # Use PBKDF2HMAC to derive a key
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,  # Fernet requires 32 bytes
            salt=salt,
            iterations=100000,
        )
        key_bytes = kdf.derive(machine_id.encode())
        key = base64.urlsafe_b64encode(key_bytes)
        return key
    except Exception as e:
        logger.error(f"Failed to derive encryption key: {e}")
        raise ValueError("Failed to derive encryption key") from e


# Cache the encryption key
_encryption_key: Optional[bytes] = None


def _get_cached_key() -> bytes:
    """Get the cached encryption key, generating it on first use."""
    global _encryption_key
    if _encryption_key is None:
        _encryption_key = _get_encryption_key()
    return _encryption_key


def save_tokens(tokens: OAuthTokens) -> None:
    """
    Save OAuth tokens to disk with Fernet encryption.

    Serializes the OAuthTokens model to JSON, encrypts it using Fernet,
    and writes it to TOKEN_FILE_PATH. Creates parent directories if needed.

    Args:
        tokens: OAuthTokens model containing the OAuth credentials to save.

    Raises:
        OSError: If file write fails.
        Exception: If encryption fails.
    """
    try:
        # Ensure parent directory exists
        TOKEN_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)

        # Serialize tokens to JSON
        tokens_dict = tokens.model_dump(mode="json")
        tokens_json = json.dumps(tokens_dict, indent=2).encode("utf-8")

        # Encrypt the JSON
        cipher = Fernet(_get_cached_key())
        encrypted_data = cipher.encrypt(tokens_json)

        # Write encrypted data to file
        with open(TOKEN_FILE_PATH, "wb") as f:
            f.write(encrypted_data)

        logger.info(f"Tokens saved and encrypted to {TOKEN_FILE_PATH}")
    except Exception as e:
        logger.error(f"Failed to save tokens: {e}")
        raise


def load_tokens() -> Optional[OAuthTokens]:
    """
    Load and decrypt OAuth tokens from disk.

    Reads the encrypted token file, decrypts it using Fernet, deserializes
    the JSON, and returns an OAuthTokens model. Returns None if the file
    doesn't exist or is corrupted (file is deleted on corruption).

    Returns:
        OAuthTokens model if tokens exist and can be decrypted, None otherwise.
    """
    # Return None if file doesn't exist
    if not TOKEN_FILE_PATH.exists():
        logger.debug(f"Token file not found at {TOKEN_FILE_PATH}")
        return None

    try:
        # Read encrypted data from file
        with open(TOKEN_FILE_PATH, "rb") as f:
            encrypted_data = f.read()

        # Decrypt the data
        cipher = Fernet(_get_cached_key())
        tokens_json = cipher.decrypt(encrypted_data)

        # Deserialize JSON to OAuthTokens model
        tokens_dict = json.loads(tokens_json.decode("utf-8"))
        tokens = OAuthTokens(**tokens_dict)

        logger.info(f"Tokens loaded and decrypted from {TOKEN_FILE_PATH}")
        return tokens

    except InvalidToken:
        logger.error(
            f"Failed to decrypt tokens (invalid token/corrupted file). "
            f"Deleting {TOKEN_FILE_PATH}"
        )
        _delete_token_file()
        return None

    except (json.JSONDecodeError, ValueError) as e:
        logger.error(
            f"Failed to deserialize tokens (corrupted file): {e}. "
            f"Deleting {TOKEN_FILE_PATH}"
        )
        _delete_token_file()
        return None

    except Exception as e:
        logger.error(f"Unexpected error loading tokens: {e}")
        return None


def delete_tokens() -> None:
    """
    Delete the encrypted token file.

    Safely removes the token file from disk if it exists.
    Does nothing silently if the file doesn't exist.
    """
    _delete_token_file()


def _delete_token_file() -> None:
    """Internal helper to delete the token file."""
    try:
        if TOKEN_FILE_PATH.exists():
            TOKEN_FILE_PATH.unlink()
            logger.info(f"Token file deleted: {TOKEN_FILE_PATH}")
    except OSError as e:
        logger.error(f"Failed to delete token file: {e}")
