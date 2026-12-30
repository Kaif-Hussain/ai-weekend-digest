import os
import sqlite3
import json
from typing import List, Dict
from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()
DB_PATH = os.environ.get("DB_PATH", "subscribers.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

ENCRYPTION_KEY = os.environ.get("DB_ENCRYPTION_KEY")
if not ENCRYPTION_KEY:
    raise RuntimeError("DB_ENCRYPTION_KEY is missing in .env file!")

cipher = Fernet(ENCRYPTION_KEY.encode())


def _use_postgres() -> bool:
    return bool(DATABASE_URL)


def _pg_conn():
    import psycopg2
    return psycopg2.connect(DATABASE_URL)


def init_db():
    if _use_postgres():
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS subscribers (
                        email TEXT PRIMARY KEY,
                        encrypted_api_key TEXT NOT NULL,
                        cached_sunday_json TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
            conn.commit()
    else:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS subscribers (
                    email TEXT PRIMARY KEY,
                    encrypted_api_key TEXT NOT NULL,
                    cached_sunday_json TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()


def upsert_subscriber(email: str, raw_api_key: str):
    normalized_email = email.lower().strip()
    encrypted_key = cipher.encrypt(raw_api_key.encode()).decode()
    if _use_postgres():
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO subscribers (email, encrypted_api_key)
                    VALUES (%s, %s)
                    ON CONFLICT(email) DO UPDATE SET encrypted_api_key = EXCLUDED.encrypted_api_key
                """, (normalized_email, encrypted_key))
            conn.commit()
    else:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""
                INSERT INTO subscribers (email, encrypted_api_key)
                VALUES (?, ?)
                ON CONFLICT(email) DO UPDATE SET encrypted_api_key=excluded.encrypted_api_key
            """, (normalized_email, encrypted_key))
            conn.commit()


def delete_subscriber(email: str) -> bool:
    normalized_email = email.lower().strip()
    if _use_postgres():
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM subscribers WHERE email = %s", (normalized_email,))
                deleted = cur.rowcount > 0
            conn.commit()
            return deleted
    else:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.execute("DELETE FROM subscribers WHERE email = ?", (normalized_email,))
            conn.commit()
            return cursor.rowcount > 0


def get_all_subscribers() -> List[Dict]:
    if _use_postgres():
        from psycopg2.extras import RealDictCursor
        with _pg_conn() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT email, encrypted_api_key, cached_sunday_json FROM subscribers")
                rows = cur.fetchall()
    else:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT email, encrypted_api_key, cached_sunday_json FROM subscribers").fetchall()

    results = []
    for row in rows:
        decrypted_key = cipher.decrypt(row["encrypted_api_key"].encode()).decode()
        results.append({
            "email": row["email"],
            "api_key": decrypted_key,
            "cached_sunday": json.loads(row["cached_sunday_json"]) if row["cached_sunday_json"] else None
        })
    return results


def save_sunday_cache(email: str, sunday_payload: Dict):
    normalized_email = email.lower().strip()
    payload_str = json.dumps(sunday_payload)
    if _use_postgres():
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE subscribers SET cached_sunday_json = %s WHERE email = %s",
                    (payload_str, normalized_email)
                )
            conn.commit()
    else:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "UPDATE subscribers SET cached_sunday_json = ? WHERE email = ?",
                (payload_str, normalized_email)
            )
            conn.commit()


def clear_sunday_cache(email: str):
    normalized_email = email.lower().strip()
    if _use_postgres():
        with _pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE subscribers SET cached_sunday_json = NULL WHERE email = %s",
                    (normalized_email,)
                )
            conn.commit()
    else:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "UPDATE subscribers SET cached_sunday_json = NULL WHERE email = ?",
                (normalized_email,)
            )
            conn.commit()
