import hmac, json, re
from dataclasses import dataclass
from fastapi import HTTPException, Request
import jwt

ROLES = {"admin", "operator", "reviewer", "viewer"}
ID = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
@dataclass(frozen=True)
class Principal:
    tenant: str
    sub: str
    role: str

def principal(data):
    p=Principal(str(data.get("tenant_id","")),str(data.get("sub","")),str(data.get("role","")))
    if not ID.fullmatch(p.tenant) or not ID.fullmatch(p.sub) or p.role not in ROLES:
        raise ValueError("Invalid identity claims")
    return p

class Auth:
    def __init__(self, settings):
        self.s=settings
        self.keys=jwt.PyJWKClient(settings.jwks_url, timeout=5) if settings.auth_mode=="oidc" else None
        self.demo={}
        if settings.auth_mode=="demo":
            data=json.loads(settings.tokens_json)
            if not isinstance(data,dict) or not data: raise ValueError("Invalid demo credentials")
            for key, value in data.items():
                if len(key)<24: raise ValueError("Demo tokens must be at least 24 characters")
                self.demo[key]=principal(value)
    def verify(self, token):
        try:
            if self.keys:
                key=self.keys.get_signing_key_from_jwt(token)
                claims=jwt.decode(token,key.key,algorithms=["RS256"],issuer=self.s.issuer,
                    audience=self.s.audience, options={"require":["exp","iss","aud","sub","iat"]})
                return principal(claims)
            for secret, p in self.demo.items():
                if hmac.compare_digest(token, secret): return p
        except Exception:
            pass
        raise HTTPException(401,"Invalid or expired bearer token",headers={"WWW-Authenticate":"Bearer"})
    def __call__(self, request: Request):
        raw=request.headers.get("Authorization","")
        if not raw.startswith("Bearer ") or len(raw)>16384:
            raise HTTPException(401,"Bearer token required",headers={"WWW-Authenticate":"Bearer"})
        return self.verify(raw[7:])

def require(p, *roles):
    if p.role not in roles: raise HTTPException(403,"Insufficient permission")

# Detection is deliberately conservative; not a complete DLP/PHI classifier.
PATTERNS = [
    ("EMAIL",r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    ("SSN",r"\b\d{3}-\d{2}-\d{4}\b"),
    ("PHONE",r"(?<![A-Za-z0-9])(?:\+1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![A-Za-z0-9])"),
    ("CARD",r"(?<![A-Za-z0-9])(?:\d[ -]?){13,19}(?![A-Za-z0-9])"),
    ("SECRET",r"\b(?:password|api[_ -]?key|secret|bearer|token)\s*[:=]\s*[^\s,;]+"),
    ("PHI",r"\b(?:patient name|patient id|medical record|mrn|diagnosis|date of birth|dob)\s*[:=]\s*[^\n;]+"),
]
def redact(text):
    counts={}
    for label,pattern in PATTERNS:
        text,n=re.subn(pattern,"["+label+"_REDACTED]",text,flags=re.I)
        if n: counts[label]=n
    return text,counts

def safe_text(text):
    return redact(text)[0]

def scrub(value):
    if isinstance(value,str): return safe_text(value)
    if isinstance(value,list): return [scrub(v) for v in value]
    if isinstance(value,dict): return {k:scrub(v) for k,v in value.items()}
    return value
