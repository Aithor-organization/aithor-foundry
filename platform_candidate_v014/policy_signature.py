"""Verify an externally signed policy digest with an independently pinned public key."""
import base64
import hashlib
import re

from . import ed25519, runtime_policy as rp
from .dependencies import Blocked, json_bytes

SCHEMA = 'foundry-policy-signature/v1'
CHECK_SCHEMA = 'foundry-policy-signature-check/v1'
SIGNATURE_KEYS = frozenset({'schema', 'alg', 'policy_id', 'policy_sha256', 'key_id', 'signature'})
HEX32 = re.compile('[0-9a-f]{64}')


def need(condition, code):
    if not condition: raise Blocked('POLICY_SIGNATURE_' + code)


def message(policy_sha256):
    return (SCHEMA + '\n' + policy_sha256).encode('ascii')


def key_id(public):
    return hashlib.sha256(public).hexdigest()


def public_key(text):
    """32-byte key from 64 lowercase or uppercase hex digits (surrounding whitespace ignored)."""
    text = text.strip().lower()
    need(HEX32.fullmatch(text) is not None, 'PUBLIC_KEY_INVALID')
    key = bytes.fromhex(text)
    point = ed25519.decompress(key)
    need(point is not None and not ed25519.weak_key(point), 'PUBLIC_KEY_INVALID')
    return key


def parsed(raw, code):
    try: value = json_bytes(raw)
    except (ValueError, UnicodeDecodeError) as exc: raise Blocked('POLICY_SIGNATURE_' + code) from exc
    need(type(value) is dict, code)
    return value


def check(policy, signature_raw, pinned_key, now):
    """Use only the policy digest and identity already re-derived by consumer.consume."""
    public = public_key(pinned_key)
    digest = policy['sha256']
    sig = parsed(signature_raw, 'FILE_INVALID')
    need(set(sig) == SIGNATURE_KEYS and sig['schema'] == SCHEMA and sig['alg'] == 'Ed25519', 'FILE_INVALID')
    need(sig['policy_sha256'] == digest and sig['policy_id'] == policy.get('policy_id'), 'NOT_FOR_THIS_POLICY')
    need(sig['key_id'] == key_id(public), 'KEY_NOT_PINNED')
    try: raw = base64.b64decode(sig['signature'], validate=True) if type(sig['signature']) is str else None
    except ValueError: raw = None
    need(raw is not None and len(raw) == 64, 'FILE_INVALID')
    need(ed25519.verify(public, message(digest), raw), 'INVALID')
    need(rp.instant(policy['issued_at']) <= now, 'NOT_YET_VALID')
    need(now < rp.instant(policy['expires_at']), 'EXPIRED')
    return {'schema': CHECK_SCHEMA, 'status': 'VALID', 'policy_sha256': digest, 'key_id': sig['key_id'],
            'revocation': 'NOT_CHECKED', 'enforcement': rp.ENFORCEMENT}
