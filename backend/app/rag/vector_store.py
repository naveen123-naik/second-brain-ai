import os
import hmac
import hashlib
import shutil
from langchain_community.vectorstores import FAISS
from app.rag.embeddings import get_embeddings
from app.utils.auth import SECRET_KEY

_SIG_FILENAME = "index.hmac"


def _compute_store_hmac(path: str) -> str:
    mac = hmac.new(SECRET_KEY.encode("utf-8"), digestmod=hashlib.sha256)
    for fname in ("index.faiss", "index.pkl"):
        fpath = os.path.join(path, fname)
        if not os.path.exists(fpath):
            raise FileNotFoundError(f"Missing vector store file: {fname}")
        mac.update(fname.encode("utf-8"))
        with open(fpath, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                mac.update(chunk)
    return mac.hexdigest()


def get_user_vector_path(user_id: int) -> str:
    # Organize user vector stores under a centralized folder
    return f"vector_db_user_{int(user_id)}"


def save_vector_store(chunks, user_id: int):
    """
    Create and save user-scoped FAISS vector database with HMAC integrity signature.
    """
    path = get_user_vector_path(user_id)
    print(f"[VS] Creating vector store for user {user_id}...")

    embeddings = get_embeddings()
    db = FAISS.from_documents(chunks, embeddings)
    db.save_local(path)

    sig = _compute_store_hmac(path)
    with open(os.path.join(path, _SIG_FILENAME), "w", encoding="utf-8") as f:
        f.write(sig)

    print(f"[VS] Vector store saved and signed at: {path}")
    return db


def load_vector_store(user_id: int):
    """
    Load user-scoped FAISS vector database after verifying HMAC integrity.
    """
    path = get_user_vector_path(user_id)
    if not os.path.exists(path):
        print(f"[VS] Vector store not found for user {user_id}")
        return None

    sig_path = os.path.join(path, _SIG_FILENAME)
    try:
        if not os.path.exists(sig_path):
            raise ValueError("Missing HMAC integrity signature")
        with open(sig_path, "r", encoding="utf-8") as f:
            stored_sig = f.read().strip()
        expected_sig = _compute_store_hmac(path)
        if not hmac.compare_digest(stored_sig, expected_sig):
            raise ValueError("HMAC integrity check failed")
    except Exception as e:
        print(f"[VS Warning] Rejecting untrusted/unsigned vector store for user {user_id}: {e}")
        shutil.rmtree(path, ignore_errors=True)
        return None

    print(f"[VS] Loading verified vector store for user {user_id}...")

    embeddings = get_embeddings()
    try:
        db = FAISS.load_local(
            path,
            embeddings,
            allow_dangerous_deserialization=True
        )
        print(f"[VS] Vector store loaded for user {user_id}")
        return db
    except Exception as e:
        print(f"[VS Warning] Failed to load vector store for user {user_id} ({e}). Removing incompatible vector index.")
        if os.path.exists(path):
            shutil.rmtree(path, ignore_errors=True)
        return None
