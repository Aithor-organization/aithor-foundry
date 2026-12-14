"""Ed25519 signature verification (RFC 8032 section 5.1), pure Python, verification only.

Foundry holds no private key, so the product carries no signing code; the organization signer (org_signer/, outside
the product) signs. Checked against the RFC 8032 section 7.1 test vectors and, where an `openssl` binary is present,
against OpenSSL (tests/test_policy_signature.py). Verification handles public data only, so it is not constant-time.

Rejected: keys or signatures of the wrong length, encodings that do not decode to a curve point, S >= L
(signature malleability, RFC 8032 5.1.7 step 1), and public keys of small order or outside the prime-order subgroup. Verification uses the cofactorless equation [S]B = R + [k]A.
"""
import hashlib

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def add(a, b):
    """Point addition in extended coordinates (X, Y, Z, T), x = X/Z, y = Y/Z, x*y = T/Z."""
    e = (a[1] - a[0]) * (b[1] - b[0]) % P; f = (a[1] + a[0]) * (b[1] + b[0]) % P
    g = 2 * a[3] * b[3] * D % P; h = 2 * a[2] * b[2] % P
    e, f, g, h = f - e, h - g, h + g, f + e
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def multiply(scalar, point):
    result = (0, 1, 1, 0)
    while scalar:
        if scalar & 1: result = add(result, point)
        point = add(point, point); scalar >>= 1
    return result


def equal(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


def recover_x(y, sign):
    if y >= P: return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0: return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P: x = x * SQRT_M1 % P
    if (x * x - x2) % P: return None
    return P - x if (x & 1) != sign else x


def decompress(data):
    if len(data) != 32: return None
    y = int.from_bytes(data, 'little'); sign = y >> 255; y &= (1 << 255) - 1
    x = recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def compress(point):
    inverse = pow(point[2], P - 2, P); x = point[0] * inverse % P; y = point[1] * inverse % P
    return (y | ((x & 1) << 255)).to_bytes(32, 'little')


BASE = (lambda y: (recover_x(y, 0), y, 1, recover_x(y, 0) * y % P))(4 * pow(5, P - 2, P) % P)


IDENTITY = (0, 1, 1, 0)


def weak_key(point):
    """True for a point of small order (identity included) or outside the prime-order subgroup: such a 'public key'
    has no matching secret and can admit forged signatures (for the identity, R = identity and S = 0 verify anything)."""
    return equal(multiply(8, point), IDENTITY) or not equal(multiply(L, point), IDENTITY)


def challenge(r_bytes, public, message):
    return int.from_bytes(hashlib.sha512(r_bytes + public + message).digest(), 'little') % L


def verify(public, message, signature):
    """True only for a valid Ed25519 signature of `message` (bytes) under the 32-byte `public` key."""
    if type(public) is not bytes or type(signature) is not bytes or type(message) is not bytes: return False
    if len(public) != 32 or len(signature) != 64: return False
    a = decompress(public); r = decompress(signature[:32])
    if a is None or r is None or weak_key(a): return False
    s = int.from_bytes(signature[32:], 'little')
    if s >= L: return False
    return equal(multiply(s, BASE), add(r, multiply(challenge(signature[:32], public, message), a)))
