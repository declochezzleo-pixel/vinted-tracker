import base64
import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


KEY_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".purchase_key")


def _local_key() -> str:
    """Clé locale créée au premier usage (fichier lisible par toi seul, jamais publié) : rien à configurer."""
    try:
        with open(KEY_FILE) as f:
            return f.read().strip()
    except FileNotFoundError:
        raw = base64.b64encode(os.urandom(32)).decode()
        fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(raw)
        return raw


def _key() -> bytes:
    raw = os.environ.get("PURCHASE_ENCRYPTION_KEY", "").strip() or _local_key()
    key = base64.b64decode(raw)
    if len(key) != 32:
        raise RuntimeError("PURCHASE_ENCRYPTION_KEY doit contenir 32 octets en base64")
    return key


def encrypt_bytes(data: bytes, aad: bytes = b"vinted-tracker-purchase") -> bytes:
    nonce = os.urandom(12)
    ct = AESGCM(_key()).encrypt(nonce, data, aad)
    return b"v1:" + base64.b64encode(nonce + ct)


def decrypt_bytes(blob: bytes, aad: bytes = b"vinted-tracker-purchase") -> bytes:
    if not blob:
        return b""
    if blob.startswith(b"v1:"):
        raw = base64.b64decode(blob[3:])
    else:
        raw = base64.b64decode(blob)
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(_key()).decrypt(nonce, ct, aad)


def encrypt_json(obj) -> bytes:
    import json
    return encrypt_bytes(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def decrypt_json(blob: bytes):
    import json
    if not blob:
        return None
    return json.loads(decrypt_bytes(blob).decode("utf-8"))

