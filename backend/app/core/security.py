from fastapi import HTTPException, Request
from typing import Optional
import httpx
from app.core.config import settings

try:
    from clerk_backend_api import Clerk, AuthenticateRequestOptions
except ImportError:  # Clerk is unnecessary for the local demo auth bridge.
    Clerk = None
    AuthenticateRequestOptions = None


# Initialize Clerk client (only if secret key is configured)
clerk_client = None
if settings.CLERK_SECRET_KEY and not settings.CLERK_SECRET_KEY.startswith("sk_test_dummy"):
    if Clerk is None:
        raise RuntimeError("Clerk auth is configured but clerk-backend-api is unavailable. Install backend/requirements.txt.")
    clerk_client = Clerk(bearer_auth=settings.CLERK_SECRET_KEY)


def _fastapi_to_httpx_request(request: Request) -> httpx.Request:
    """Convert FastAPI Request to httpx Request for Clerk SDK."""
    url = str(request.url)
    headers = dict(request.headers)
    method = request.method
    return httpx.Request(method, url, headers=headers)


def get_current_user_id(request: Request) -> str:
    """
    Extract and verify Clerk JWT from Authorization header.
    Returns the user_id (Clerk user ID).
    In demo mode (no real Clerk credentials), returns a demo user ID.
    """
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    token = auth_header.split(" ")[1]

    # Demo mode: if no real Clerk client, accept any token and return demo user
    if clerk_client is None:
        return "demo_user_123"

    try:
        # Verify the session token using Clerk SDK
        httpx_request = _fastapi_to_httpx_request(request)
        request_state = clerk_client.authenticate_request(
            httpx_request,
            AuthenticateRequestOptions()
        )
        if not request_state.is_signed_in:
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        return request_state.payload.get("sub", "")
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Authentication failed: {str(e)}")


async def get_current_user(request: Request) -> dict:
    """
    Get current user info from Clerk.
    Returns user payload including user_id.
    In demo mode, returns demo user info.
    """
    user_id = get_current_user_id(request)

    # Demo mode
    if clerk_client is None:
        return {
            "user_id": "demo_user_123",
            "email": "demo@example.com",
            "first_name": "Demo",
            "last_name": "User",
        }

    try:
        user = clerk_client.users.get(user_id=user_id)
        return {
            "user_id": user.id,
            "email": user.email_addresses[0].email_address if user.email_addresses else "",
            "first_name": user.first_name,
            "last_name": user.last_name,
        }
    except Exception:
        # Fallback: return minimal user info
        return {"user_id": user_id}
