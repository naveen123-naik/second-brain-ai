import os
import hashlib
import json
import base64
import hmac
import secrets
import bcrypt
from datetime import datetime, timedelta, timezone
from fastapi import Header, HTTPException, Depends, status, Cookie
from sqlalchemy.orm import Session
from app.config import ENV, AUTH_REQUIRED
from app.database import get_db
from app.models.user import User

SECRET_KEY = os.getenv("JWT_SECRET", "").strip()
if not SECRET_KEY:
    if ENV == "production":
        raise RuntimeError("JWT_SECRET environment variable must be set in production.")
    SECRET_KEY = secrets.token_urlsafe(32)
    print("[Auth Warning] JWT_SECRET not set; using an ephemeral development secret.")

def hash_password(password: str) -> str:
    pw_bytes = password.encode('utf-8')
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pw_bytes, salt).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        # Check if bcrypt hashed
        if hashed.startswith('$2b$') or hashed.startswith('$2a$'):
            return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))
            
        # Fallback to PBKDF2
        decoded = base64.b64decode(hashed.encode())
        salt = decoded[:16]
        stored_hash = decoded[16:]
        new_hash = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 100000)
        return hmac.compare_digest(stored_hash, new_hash)
    except Exception:
        return False

# Base64 URL helper functions for JWT encoding/decoding without external dependencies
def base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('utf-8')

def base64url_decode(data: str) -> bytes:
    padding = '=' * ((4 - (len(data) % 4)) % 4)
    return base64.urlsafe_b64decode(data + padding)

def create_jwt(payload: dict, expires_in: timedelta) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    payload_copy = payload.copy()
    payload_copy["exp"] = int((datetime.now(timezone.utc) + expires_in).timestamp())
    
    header_json = json.dumps(header, separators=(',', ':')).encode('utf-8')
    payload_json = json.dumps(payload_copy, separators=(',', ':')).encode('utf-8')
    
    unsigned_token = f"{base64url_encode(header_json)}.{base64url_encode(payload_json)}"
    
    signature = hmac.new(
        SECRET_KEY.encode('utf-8'),
        unsigned_token.encode('utf-8'),
        hashlib.sha256
    ).digest()
    
    return f"{unsigned_token}.{base64url_encode(signature)}"

def decode_jwt(token: str) -> dict:
    try:
        parts = token.split('.')
        if len(parts) != 3:
            raise ValueError("Invalid token parts")
        
        unsigned_token = f"{parts[0]}.{parts[1]}"
        signature = base64url_decode(parts[2])
        
        expected_sig = hmac.new(
            SECRET_KEY.encode('utf-8'),
            unsigned_token.encode('utf-8'),
            hashlib.sha256
        ).digest()
        
        if not hmac.compare_digest(signature, expected_sig):
            raise ValueError("Signature mismatch")

        header = json.loads(base64url_decode(parts[0]).decode('utf-8'))
        if header.get("alg") != "HS256":
            raise ValueError("Unsupported algorithm")
            
        payload = json.loads(base64url_decode(parts[1]).decode('utf-8'))
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or exp < int(datetime.now(timezone.utc).timestamp()):
            raise ValueError("Token expired")
            
        return payload
    except Exception:
        return None

def _get_or_create_guest_user(db: Session) -> User:
    guest_email = os.getenv("DEFAULT_GUEST_EMAIL", "guest@secondbrain.local").strip().lower()
    user = db.query(User).filter(User.email == guest_email).first()
    if not user:
        user = User(
            email=guest_email,
            hashed_password=None,
            name="Guest",
            auth_provider="guest",
            profile_picture="https://api.dicebear.com/7.x/bottts/svg?seed=Archivist",
            role="user",
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def get_current_user(
    authorization: str = Header(None),
    access_token: str = Cookie(None),
    db: Session = Depends(get_db)
):
    token = None
    if authorization and authorization.startswith("Bearer "):
        parts = authorization.split(" ", 1)
        if len(parts) == 2 and parts[1].strip():
            token = parts[1].strip()
    elif access_token:
        token = access_token

    if not token:
        if not AUTH_REQUIRED:
            return _get_or_create_guest_user(db)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication token"
        )
    payload = decode_jwt(token)
    if not payload or payload.get("type") != "access" or payload.get("action"):
        if not AUTH_REQUIRED:
            return _get_or_create_guest_user(db)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token invalid or expired"
        )
    user_id = payload.get("sub")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account suspended"
        )
    return user

def get_verified_user(current_user: User = Depends(get_current_user)):
    if not current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification required"
        )
    return current_user
