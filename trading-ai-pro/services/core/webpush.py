"""Web Push mínimo (RFC 8291 aes128gcm + VAPID RFC 8292) sobre `cryptography`.

Se implementa aquí porque pywebpush depende de http-ece, que no compila en todos los entornos.
"""
from __future__ import annotations

import base64
import json
import os
import struct
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
from cryptography.hazmat.primitives import hmac

RS = 4096


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pub_bytes(pub: ec.EllipticCurvePublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _extract(salt: bytes, ikm: bytes) -> bytes:
    h = hmac.HMAC(salt, hashes.SHA256())
    h.update(ikm)
    return h.finalize()


def _expand(prk: bytes, info: bytes, n: int) -> bytes:
    return HKDFExpand(hashes.SHA256(), n, info).derive(prk)


class Vapid:
    def __init__(self, private_key: ec.EllipticCurvePrivateKey):
        self.key = private_key

    @classmethod
    def generate(cls) -> "Vapid":
        return cls(ec.generate_private_key(ec.SECP256R1()))

    @classmethod
    def from_raw(cls, raw_b64u: str) -> "Vapid":
        return cls(ec.derive_private_key(int.from_bytes(unb64u(raw_b64u), "big"), ec.SECP256R1()))

    def raw_private(self) -> str:
        return b64u(self.key.private_numbers().private_value.to_bytes(32, "big"))

    def public_b64u(self) -> str:
        return b64u(_pub_bytes(self.key.public_key()))

    def jwt(self, aud: str, sub: str, exp: int) -> str:
        h = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        c = b64u(json.dumps({"aud": aud, "exp": exp, "sub": sub}, separators=(",", ":")).encode())
        sig = self.key.sign(f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(sig)
        return f"{h}.{c}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None,
            as_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    ua_pub_b = unb64u(p256dh)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_b)
    as_key = as_key or ec.generate_private_key(ec.SECP256R1())
    as_pub_b = _pub_bytes(as_key.public_key())
    shared = as_key.exchange(ec.ECDH(), ua_pub)
    ikm = _expand(_extract(unb64u(auth), shared), b"WebPush: info\x00" + ua_pub_b + as_pub_b, 32)
    salt = salt or os.urandom(16)
    prk = _extract(salt, ikm)
    cek = _expand(prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _expand(prk, b"Content-Encoding: nonce\x00", 12)
    if len(payload) > RS - 17 - 86:
        raise ValueError("payload demasiado grande")
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!I", RS) + bytes([len(as_pub_b)]) + as_pub_b + ct


def decrypt(body: bytes, ua_key: ec.EllipticCurvePrivateKey, auth: bytes) -> bytes:
    """Lado receptor (solo para tests)."""
    salt, idlen = body[:16], body[20]
    as_pub_b = body[21:21 + idlen]
    ct = body[21 + idlen:]
    ua_pub_b = _pub_bytes(ua_key.public_key())
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub_b))
    ikm = _expand(_extract(auth, shared), b"WebPush: info\x00" + ua_pub_b + as_pub_b, 32)
    prk = _extract(salt, ikm)
    pt = AESGCM(_expand(prk, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
        _expand(prk, b"Content-Encoding: nonce\x00", 12), ct, None)
    return pt.rstrip(b"\x00")[:-1]


def request(sub: dict, payload: dict, vapid: Vapid, subject: str, ttl: int = 3600, now: float | None = None):
    """Devuelve (url, headers, body) listos para POST."""
    ep = sub["endpoint"]
    u = urlsplit(ep)
    if u.scheme != "https":
        raise ValueError("endpoint debe ser https")
    body = encrypt(json.dumps(payload, ensure_ascii=False).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    exp = int((now or time.time()) + 12 * 3600)
    headers = {"TTL": str(ttl), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
               "Urgency": "high",
               "Authorization": f"vapid t={vapid.jwt(f'{u.scheme}://{u.netloc}', subject, exp)}, k={vapid.public_b64u()}"}
    return ep, headers, body


__all__ = ["Vapid", "encrypt", "decrypt", "request", "b64u", "unb64u"]
