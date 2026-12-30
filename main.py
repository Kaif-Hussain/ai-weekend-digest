import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr
from google.genai import Client
from dotenv import load_dotenv

from database import init_db, upsert_subscriber, delete_subscriber, save_sunday_cache
from agent import run_digest_for_user
from mailer import send_weekend_email
from scheduler import start_scheduler, run_saturday_dispatch, run_sunday_dispatch

load_dotenv()

CRON_SECRET = os.environ.get("CRON_SECRET", "").strip()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler = start_scheduler()
    yield
    scheduler.shutdown()


app = FastAPI(title="AI Weekend Digest (BYOK)", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


class UserCredentials(BaseModel):
    email: EmailStr
    api_key: str


class UnsubscribeRequest(BaseModel):
    email: EmailStr


def verify_gemini_key(api_key: str):
    """Performs a zero-token metadata check to verify the user's Gemini API key."""
    try:
        client = Client(api_key=api_key.strip())
        next(iter(client.models.list()))
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid Gemini API key. Please check your key in Google AI Studio."
        )


@app.get("/")
async def serve_ui():
    return FileResponse(
        "static/index.html",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post("/api/subscribe")
async def subscribe(payload: UserCredentials):
    verify_gemini_key(payload.api_key)
    upsert_subscriber(payload.email, payload.api_key.strip())
    return {
        "status": "subscribed",
        "message": f"Connected! {payload.email} will receive Pick #1 on Saturday and Pick #2 on Sunday."
    }


@app.post("/api/preview")
async def preview_digest(payload: UserCredentials):
    """Runs the ADK pipeline immediately with the user's own key and shows the results in UI."""
    verify_gemini_key(payload.api_key)
    try:
        digest = await run_digest_for_user(payload.email, payload.api_key.strip())
        return {"status": "ok", "digest": digest}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"ADK Agent Error: {str(e)}")


@app.post("/api/test-email-now")
async def test_email_now(payload: UserCredentials):
    """Test endpoint: immediately runs the ADK agent, sends Saturday #1 email, and caches Sunday #2."""
    verify_gemini_key(payload.api_key)
    upsert_subscriber(payload.email, payload.api_key.strip())
    try:
        digest = await run_digest_for_user(payload.email, payload.api_key.strip())
        send_weekend_email(payload.email, "SATURDAY", "#1 TOP PICK OF THE WEEK", digest["saturday"])
        save_sunday_cache(payload.email, digest["sunday"])
        return {
            "status": "sent",
            "message": f"Saturday #1 email sent to {payload.email}! Sunday #2 cached in DB.",
            "digest": digest
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Test Dispatch Error: {str(e)}")


@app.post("/api/unsubscribe")
async def unsubscribe(payload: UnsubscribeRequest):
    removed = delete_subscriber(payload.email)
    if not removed:
        raise HTTPException(status_code=404, detail="Email not found in subscriber list.")
    return {"status": "deleted", "message": "Your email and encrypted API key have been permanently wiped."}


@app.post("/api/cron/saturday")
async def trigger_saturday_cron(x_cron_secret: str = Header(default="")):
    """External cron webhook: wakes container every Saturday 09:00 IST to dispatch Pick #1 & cache Pick #2."""
    if not CRON_SECRET or x_cron_secret != CRON_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized cron trigger")
    await run_saturday_dispatch()
    return {"status": "ok", "job": "saturday_dispatch_completed"}


@app.post("/api/cron/sunday")
async def trigger_sunday_cron(x_cron_secret: str = Header(default="")):
    """External cron webhook: wakes container every Sunday 09:00 IST to dispatch cached Pick #2."""
    if not CRON_SECRET or x_cron_secret != CRON_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized cron trigger")
    await run_sunday_dispatch()
    return {"status": "ok", "job": "sunday_dispatch_completed"}