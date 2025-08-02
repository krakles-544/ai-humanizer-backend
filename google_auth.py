import os
from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy.orm import Session
from auth import create_access_token, get_db
from models import User
import httpx
from urllib.parse import urlencode
from dotenv import load_dotenv

load_dotenv()

router = APIRouter()

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
REDIRECT_URI = "http://localhost:8000/auth/google/callback"

if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
    raise RuntimeError("Missing Google OAuth credentials in .env file")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

# 1. Redirect to Google OAuth manually
@router.get("/auth/google")
async def login_via_google():
    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": REDIRECT_URI,
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    return RedirectResponse(auth_url)

# 2. Handle callback manually
@router.get("/auth/google/callback")
async def google_auth_callback(request: Request, db: Session = Depends(get_db)):
    code = request.query_params.get("code")
    if not code:
        raise HTTPException(status_code=400, detail="Missing authorization code")

    async with httpx.AsyncClient() as client:
        token_resp = await client.post(GOOGLE_TOKEN_URL, data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
        })
        token_data = token_resp.json()

        if "error" in token_data:
            raise HTTPException(status_code=400, detail=token_data["error_description"])

        # 3. Get user info
        access_token = token_data["access_token"]
        userinfo_resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"}
        )
        user_info = userinfo_resp.json()

    email = user_info.get("email")
    name = user_info.get("name")

    if not email:
        raise HTTPException(status_code=400, detail="Email not found in user info")

    print("Token response:", token_resp.text)
    print("User info:", user_info)
    # 4. Create or fetch user
    user = db.query(User).filter(User.username == email).first()
    if not user:
        user = User(username=email, email=email, hashed_password="", full_name=name)  # No password since Google is used
        db.add(user)
        db.commit()
        db.refresh(user)

    # 5. Generate JWT token
    token = create_access_token(data={"sub": user.username})

    # 6. Set token in cookie
    response = JSONResponse(content={"message": "Login successful via Google"})
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure= True,  # Set to True in production (with HTTPS)
        samesite="none",  # Use "none" if your frontend is on a different domain and served over HTTPS
        max_age=60 * 60,  # 1 hour
        path="/"
    )

    return response

