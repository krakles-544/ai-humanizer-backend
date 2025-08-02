from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, List, Dict
from functools import lru_cache
from models import SessionLocal, HumanizeLog, init_db, User
from auth import create_access_token, get_current_user, get_db
from sqlalchemy.orm import Session
from datetime import timedelta
from google_auth import router as google_auth_router
from starlette.middleware.sessions import SessionMiddleware
from fastapi.middleware.cors import CORSMiddleware
import httpx
import os
import difflib
from dotenv import load_dotenv

load_dotenv()

# ✅ Debug print to confirm secret key load
print("Loaded secret key is:", os.getenv("SESSION_SECRET_KEY"))

app = FastAPI()

origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "https://r4txjlfs-3000.uks1.devtunnels.ms/",
    "https://humane-ai-livid.vercel.app"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# ✅ Fix #1: Improved session middleware config
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET_KEY", "your-session-secret"),
    same_site="none",        # Allows cookies on GET redirects
    https_only=False        # Needed for http://localhost in dev
)

# ✅ Fix #2: Consistent domain is required — match with Google Console
app.include_router(google_auth_router)

PRESET_PERSONAS = {
    "kind_grandma": {
        "tone": "gentle",
        "audience": "anxious young adult",
        "mood": "reassuring"
    },
    "corporate_hr": {
        "tone": "formal",
        "audience": "job applicant",
        "mood": "neutral"
    },
    "snarky_intern": {
        "tone": "sarcastic",
        "audience": "social media",
        "mood": "playful"
    },
    "tech_bro": {
        "tone": "motivational",
        "audience": "startup founder",
        "mood": "excited"
    }
}

class HumanizeRequest(BaseModel):
    text: str
    tone: Optional[str] = None
    audience: Optional[str] = None
    mood: Optional[str] = None
    persona: Optional[str] = None

class HumanizeResponse(BaseModel):
    original: str
    humanized: str
    tone_used: str
    notes: Optional[str]
    diff: Optional[List[Dict[str, str]]] = None

class SignupRequest(BaseModel):
    username: str
    email: str
    password: str

class LoginRequest(BaseModel):
    identifier: str  # can be username or email
    password: str
 

@lru_cache(maxsize=100)
def cached_ai_humanize(text: str, tone:str, audience: str, mood: str) -> str:
    print(" Cache MISS - calling Groq")
    return uncached_ai_humanize(text, tone, audience, mood)

def uncached_ai_humanize(text: str, tone: str, audience: str, mood: str) -> str:
    prompt = (
        f"Take the following text and rewrite it to sound more human, based on these parameters:\n"
        f"- Tone: {tone}\n"
        f"- Audience: {audience}\n"
        f"- Mood: {mood}\n\n"
        f"Original Text: \"{text}\"\n\n"
        f"Humanized Version:"
    )

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise Exception("Missing GROQ_API_KEY in .env file")
    
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    data = {
        "model": "llama3-70b-8192",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7
    }

    response = httpx.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers=headers,
        json=data
    )

    if response.status_code != 200:
        print("GROQ API ERROR: ", response.text)
        raise Exception(f"Groq API error: {response.status_code}")

    return response.json()["choices"][0]["message"]["content"].strip()

def generate_diff(original: str, humanized: str):
    original_words = original.split()
    humanized_words = humanized.split()

    diff = difflib.ndiff(original_words, humanized_words)
    result = []

    for d in diff:
        code = d[0]
        word = d[2:]
        if code == ' ':
            result.append({"type": "unchanged", "text": word})
        elif code == '-':
            result.append({"type": "removed", "text": word})
        elif code == '+':
            result.append({"type": "added", "text": word})
    
    return result

@app.post("/humanize", response_model=HumanizeResponse)
def humanize(
    request: HumanizeRequest,
    current_user: Optional[User] = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        if request.persona and request.persona in PRESET_PERSONAS:
            persona = PRESET_PERSONAS[request.persona]
            tone = persona["tone"]
            audience = persona["audience"]
            mood = persona["mood"]
        else:
            tone = request.tone or "neutral"
            audience = request.audience or "general"
            mood = request.mood or "default"

        improved_text = cached_ai_humanize(request.text, tone, audience, mood)
        diff = generate_diff(request.text, improved_text)

        db = SessionLocal()
        try:
            log_entry = HumanizeLog(
                input_text=request.text,
                humanized=improved_text,
                tone=tone,
                audience=audience,
                mood=mood,
                persona=request.persona or "",
                user_id=current_user.id if current_user else None
            )
            db.add(log_entry)
            db.commit()
        finally:
            db.close()

        return HumanizeResponse(
            original=request.text,
            humanized=improved_text,
            tone_used=tone,
            notes=f"Generated using Groq's LLaMA 3 with{' persona: ' + request.persona if request.persona else ' custom tone settings'}.",
            diff=diff
        )
    except Exception as e:
        print("SERVER ERROR:", str(e))
        return JSONResponse(
            status_code=500,
            content={
                "error": str(e),
                "message": "AI had a meltdown. Probably your fault, but maybe Groq's. Try again."
            }
        )
    
@app.post("/signup")
def signup(request: SignupRequest, db: Session = Depends(get_db)):
    existing = db.query(User).filter(User.username == request.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="Username already taken")
    
    user = User(
        username=request.username,
        hashed_password=User.hash_password(request.password)
    )
    db.add(user)
    db.commit()
    
    # ✅ Generate JWT token
    token = create_access_token(
        data={"sub": user.username},
        expires_delta=timedelta(minutes=60)
    )

    # ✅ Set cookie in response
    response = JSONResponse(content={"message": "User created and logged in"})
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=True,       # Set to True in production
        samesite="none",     # Or "none" if you're cross-site
        max_age=60 * 60,
        path="/"
    )
    return response


@app.post("/login")
def login(request: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(
        (User.username == request.identifier) | (User.email == request.identifier)
    ).first()

    if not user or not user.verify_password(request.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = create_access_token(data={"sub": user.username}, expires_delta=timedelta(minutes=60))

    response = JSONResponse(content={"message": "Login successful"})
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=False,  # Change to True in production
        samesite="lax",
        max_age=60 * 60,
        path="/"
    )
    return response


@app.get("/me")
def read_me(current_user: User = Depends(get_current_user)):
    return {"username": current_user.username}

@app.get("/logs", response_model=List[HumanizeResponse])
def get_logs(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    logs = db.query(HumanizeLog).filter(HumanizeLog.user_id == current_user.id).all()

    return [
        HumanizeResponse(
            original=log.input_text,
            humanized=log.humanized,
            tone_used=log.tone,
            notes=f"From your session on {log.timestamp.strftime('%Y-%m-%d %H:%M')}",
            diff=[]
        )
        for log in logs
    ]
@app.get("/debug-token")
def debug_token(request: Request):
    return {"cookies": request.cookies}

init_db()
