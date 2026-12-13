"""IEC Login Module."""

import json
import logging
import os
import random
import re
import string
import time
from typing import Any, Optional, Tuple

import aiofiles
import jwt
import pkce
from aiohttp import ClientSession
from cryptography.fernet import Fernet
from jwt import PyJWKClient

from iec_api import commons
from iec_api.models.exceptions import IECLoginError
from iec_api.models.jwt import JWT

logger = logging.getLogger(__name__)

# Environment variables for security
APP_CLIENT_ID = os.environ.get("IEC_CLIENT_ID", "0oaqf6zr7yEcQZqqt2p7")
CODE_CHALLENGE_METHOD = "S256"
APP_REDIRECT_URI = os.environ.get("IEC_REDIRECT_URI", "com.iecrn:/")
IEC_OKTA_BASE_URL = os.environ.get("IEC_OKTA_BASE_URL", "https://iec-ext.okta.com")

# JWKS for JWT signature verification
JWKS_URL = os.environ.get("IEC_JWKS_URL", f"{IEC_OKTA_BASE_URL}/oauth2/default/v1/keys")
_jwks_client: Optional[PyJWKClient] = None


async def authorize_session(session: ClientSession, session_token) -> Tuple[str, str]:
    """
    Authorizes a session using the provided session token.
    Args:
        session: The aiohttp ClientSession object.
        session_token (str): The session token to be used for authorization.
    Returns:
        Tuple[str, str]: The code obtained from the authorization response and the code verifier.
    """
    # Generate PKCE pair per authentication flow for security
    code_verifier, code_challenge = pkce.generate_pkce_pair()
    state = "".join(random.choice(string.digits + string.ascii_letters) for _ in range(12))

    authorize_url = (
        f"{IEC_OKTA_BASE_URL}/oauth2/default/v1/authorize?"
        f"client_id={APP_CLIENT_ID}&"
        f"response_type=id_token+code&"
        f"response_mode=form_post&"
        f"scope=openid%20email%20profile%20offline_access&"
        f"redirect_uri={APP_REDIRECT_URI}&"
        f"state={state}&"
        f"nonce=abc123&"
        f"code_challenge_method=S256&"
        f"sessionToken={session_token}&"
        f"code_challenge={code_challenge}"
    )

    authorize_response = await commons.send_non_json_get_request(
        session=session, url=authorize_url, encoding="unicode-escape"
    )
    code_matches = re.findall(
        r"<input type=\"hidden\" name=\"code\" value=\"(.+)\"\/>",
        authorize_response.encode("latin1").decode("utf-8"),
    )
    if not code_matches:
        raise IECLoginError(
            -1,
            "Could not extract authorization code from IEC login page. "
            "Please enter the OTP code manually if you have it, or try again later.",
        )
    code = code_matches[0]
    return code, code_verifier


def _get_factor_type(factor: dict) -> str:
    """Get human-readable factor type."""
    factor_type = factor.get("factorType", "")
    email = factor.get("profile", {}).get("email", "")
    # IEC delivers SMS via an email-to-SMS gateway: an "email" factor whose
    # profile address is @sns.iec.co.il is actually the SMS factor.
    if factor_type == "email" and "@sns.iec.co.il" in email:
        return "sms"
    if factor_type == "sms":
        return "sms"
    if factor_type == "email":
        return "email"
    # For unknown factor types, check if email exists in profile
    if "@" in email and ".il" in email:
        return "email"
    return factor_type or "unknown"


def _select_factor(factors: list[dict], prefer_sms: bool = True) -> dict:
    """Select the preferred factor from the list."""
    selected_factor = factors[0]
    if len(factors) > 1:
        for factor in factors:
            is_sms = _get_factor_type(factor) == "sms"
            if (prefer_sms and is_sms) or (not prefer_sms and not is_sms):
                selected_factor = factor
                break
    return selected_factor


async def get_auth_factors(session: ClientSession, user_id: str) -> Tuple[str, list[dict]]:
    """
    Get the available factors for authentication.
    Args:
        session: The aiohttp ClientSession object.
        user_id (str): The user ID be used for authorization.
    Returns:
        Tuple[str, list[dict]]: [The state token, the list of factors]
    """
    data = {"username": f"{user_id}@iec.co.il"}
    headers = {"accept": "application/json", "content-type": "application/json"}

    response = await commons.send_post_request(
        session=session, url=f"{IEC_OKTA_BASE_URL}/api/v1/authn", json_data=data, headers=headers
    )
    return response.get("stateToken", ""), response.get("_embedded", {}).get("factors", [])


async def get_first_factor_id(session: ClientSession, user_id: str, prefer_sms: bool = True) -> Tuple[str, str]:
    """
    Function to get the first factor ID using the provided ID.
    Args:
        session: The aiohttp ClientSession object.
        user_id (str): The user ID be used for authorization.
        prefer_sms (bool): Whether to prefer SMS if multiple factors exist.
    Returns:
        Tuple[str, str]: [The state token, the factor id]
    """
    state_token, factors = await get_auth_factors(session, user_id)
    selected_factor = _select_factor(factors, prefer_sms)
    return state_token, selected_factor["id"]


async def send_otp_code(
    session: ClientSession, factor_id: Optional[str], state_token: str, pass_code: Optional[str] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Send OTP code for factor verification and return the session token and factor type.

    Args:
        session: The aiohttp ClientSession object.
        factor_id (Optional[str]): The identifier of the factor for verification.
        state_token (str): The state token for the verification process.
        pass_code (Optional[str], optional): The pass code for verification. Defaults to None.

    Returns:
        Tuple[Optional[str], Optional[str]]: A tuple containing the session token and the factor type.
    """
    data = {"stateToken": state_token}
    if pass_code:
        data["passCode"] = pass_code
    headers = {"accept": "application/json", "content-type": "application/json"}

    response = await commons.send_post_request(
        session=session,
        url=f"{IEC_OKTA_BASE_URL}/api/v1/authn/factors/{factor_id}/verify",
        json_data=data,
        headers=headers,
    )

    session_token = response.get("sessionToken")
    factor_obj = response.get("_embedded", {}).get("factor", {})
    factor_type = _get_factor_type(factor_obj)

    if response.get("status") in ("SUCCESS", "MFA_CHALLENGE"):
        return session_token, factor_type

    # Handle case where verification fails or returns unexpected status
    logger.warning(
        "OTP verification failed for factor %s: status=%s, response=%s",
        factor_id,
        response.get("status"),
        response,
    )
    return None, None


async def get_access_token(session: ClientSession, code: str, code_verifier: str) -> JWT:
    """
    Get the access token using the provided authorization code.
    Args:
        session: The aiohttp ClientSession object.
        code (str): The authorization code.
        code_verifier (str): The PKCE code verifier for token exchange.
    Returns:
        JWT: The access token as a JWT object.
    """
    data = {
        "client_id": APP_CLIENT_ID,
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": APP_REDIRECT_URI,
        "code": code,
    }
    response = await commons.send_post_request(
        session=session, url=f"{IEC_OKTA_BASE_URL}/oauth2/default/v1/token", data=data
    )
    return JWT.from_dict(response)


OTP_METHOD_EMAIL = "email"
OTP_METHOD_SMS = "sms"


def _parse_otp_method(method: str) -> bool:
    """Parse OTP method string to prefer_sms boolean."""
    if method == OTP_METHOD_SMS:
        return True
    if method == OTP_METHOD_EMAIL:
        return False
    # Default to SMS for backward compatibility
    return True


async def first_login(
    session: ClientSession, id_number: str, otp_method: str = OTP_METHOD_SMS
) -> Tuple[str, str, Optional[str], str]:
    """
    Perform the first login for a user.

    Args:
        session: The aiohttp ClientSession object.
        id_number (str): The user's ID number.
        otp_method (str): The OTP method to use. One of: "email" or "sms".
            Defaults to "sms" for backward compatibility.

    Returns:
        Tuple[str, str, Optional[str], str]: A tuple containing:
        - state token
        - factor ID
        - session token (may be None)
        - factor type
    """

    try:
        # Get the available factors and state token
        state_token, factors = await get_auth_factors(session, id_number)
        prefer_sms = _parse_otp_method(otp_method)
        selected_factor = _select_factor(factors, prefer_sms)
        factor_id = selected_factor["id"]
        factor_type = _get_factor_type(selected_factor)

        # Send OTP code and get session token
        session_token, _ = await send_otp_code(session, factor_id, state_token)

        return state_token, factor_id, session_token, factor_type
    except Exception as error:
        logger.warning(f"Failed at first login: {error}")
        raise IECLoginError(-1, "Failed at first login") from error


async def verify_otp_code(session: ClientSession, factor_id: str, state_token: str, otp_code: str) -> JWT:
    """
    Verify the OTP code for the given factor_id, state_token, and otp_code and return the JWT.

    Args:
        session: The aiohttp ClientSession object.
        factor_id (str): The factor ID for the OTP verification.
        state_token (str): The state token for the OTP verification.
        otp_code (str): The OTP code to be verified.

    Returns:
        JWT: The JSON Web Token (JWT) for the authorized session.
    """
    try:
        otp_session_token, _ = await send_otp_code(session, factor_id, state_token, otp_code)
        if not otp_session_token:
            raise IECLoginError(-1, "OTP verification failed: no session token")
        code, code_verifier = await authorize_session(session, otp_session_token)
        jwt_token = await get_access_token(session, code, code_verifier)
        return jwt_token
    except Exception as error:
        logger.warning(f"Failed at OTP verification: {error}")
        raise IECLoginError(-1, "Failed at OTP verification") from error


async def manual_authorization(session: ClientSession, id_number, prefer_sms: bool = True) -> JWT:  # pragma: no cover
    """Get authorization token from IEC API."""
    if not id_number:
        id_number = await commons.read_user_input("Enter your ID Number: ")
    otp_method = OTP_METHOD_SMS if prefer_sms else OTP_METHOD_EMAIL
    state_token, factor_id, session_token, factor_type = await first_login(session, id_number, otp_method)
    if not state_token:
        logger.error("Failed to send OTP")
        raise IECLoginError(-1, "Failed to send OTP, no state_token")

    otp_code = await commons.read_user_input(f"Enter your OTP code sent to your {factor_type}: ")
    jwt_token = await verify_otp_code(session, factor_id, state_token, otp_code)
    logger.debug(
        f"Access token: {jwt_token.access_token}\n"
        f"Refresh token: {jwt_token.refresh_token}\n"
        f"id_token: {jwt_token.id_token}"
    )
    return jwt_token


async def refresh_token(session: ClientSession, token: JWT) -> JWT:
    """Refresh IEC JWT token."""
    headers = {"accept": "application/json", "content-type": "application/x-www-form-urlencoded"}
    data = {
        "client_id": APP_CLIENT_ID,
        "redirect_uri": APP_REDIRECT_URI,
        "refresh_token": token.refresh_token,
        "grant_type": "refresh_token",
        "scope": "openid email profile offline_access",
    }
    response = await commons.send_post_request(
        session=session, url=f"{IEC_OKTA_BASE_URL}/oauth2/default/v1/token", data=data, headers=headers
    )
    return JWT.from_dict(response)


async def save_token_to_file(token: JWT, path: str = "token.json") -> None:
    """
    Save token to file with optional encryption.
    If IEC_TOKEN_ENCRYPTION_KEY env var is set, encrypts the token using Fernet (AES-128).
    """
    fernet = _get_fernet()
    token_json = json.dumps(token.to_dict())

    if fernet:
        # Encrypt token before saving
        encrypted_data = fernet.encrypt(token_json.encode())
        async with aiofiles.open(path, mode="wb") as f:
            await f.write(encrypted_data)
    else:
        # Save as plain text (backward compatible)
        async with aiofiles.open(path, mode="w", encoding="utf-8") as f:
            await f.write(token_json)


def _get_jwks_client() -> PyJWKClient:
    """Get or create JWKS client for JWT signature verification."""
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(JWKS_URL)
    return _jwks_client


def _get_encryption_key() -> bytes | None:
    """Get encryption key from environment variable."""
    key = os.environ.get("IEC_TOKEN_ENCRYPTION_KEY")
    if key:
        return key.encode()
    return None


def _get_fernet() -> Fernet | None:
    """Get Fernet instance if encryption key is available."""
    key = _get_encryption_key()
    if key:
        return Fernet(key)
    return None


def decode_token(token: JWT, verify: bool = True) -> dict[str, Any]:
    """
    Decode and verify JWT token.
    Args:
        token: The JWT token to decode.
        verify: Whether to verify the token signature (default: True).
    Returns:
        dict: The decoded token claims.
    """
    if verify:
        jwks_client = _get_jwks_client()
        signing_key = jwks_client.get_signing_key_from_jwt(token.id_token)
        return jwt.decode(
            token.id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=APP_CLIENT_ID,
        )
    else:
        return jwt.decode(token.id_token, options={"verify_signature": False}, algorithms=["RS256"])


async def load_token_from_file(path: str = "token.json") -> JWT:
    """
    Load token from file with optional decryption.
    If IEC_TOKEN_ENCRYPTION_KEY env var is set, decrypts the token using Fernet.
    Falls back to plain text for backward compatibility.
    """
    fernet = _get_fernet()

    if fernet:
        # Try to read as encrypted file
        async with aiofiles.open(path, "rb") as f:
            encrypted_data = await f.read()
        try:
            decrypted_data = fernet.decrypt(encrypted_data)
            contents = decrypted_data.decode("utf-8")
        except Exception:
            # If decryption fails, try reading as plain text (backward compatible)
            async with aiofiles.open(path, "r", encoding="utf-8") as f:
                contents = await f.read()
    else:
        # Read as plain text
        async with aiofiles.open(path, "r", encoding="utf-8") as f:
            contents = await f.read()

    jwt_data = JWT.from_dict(json.loads(contents))

    # decode token to verify validity (without signature verification to handle expired tokens)
    decode_token(jwt_data, verify=False)

    return jwt_data


def get_token_remaining_time_to_expiration(token: JWT):
    decoded_token = decode_token(token, verify=False)
    return decoded_token["exp"] - int(time.time())
