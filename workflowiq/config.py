import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

@dataclass(frozen=True)
class Settings:
    db: str
    auth_mode: str
    tokens_json: str
    issuer: str
    audience: str
    jwks_url: str
    llm_url: str
    llm_key: str
    llm_model: str
    mcp_url: str
    mcp_token: str
    worker_poll: float = 1.0

    @classmethod
    def from_env(cls):
        s = cls(os.getenv("WORKFLOWIQ_DB", "data/workflowiq.db"),
                os.getenv("AUTH_MODE", "oidc"), os.getenv("DEMO_TOKENS_JSON", ""),
                os.getenv("OIDC_ISSUER",""), os.getenv("OIDC_AUDIENCE",""), os.getenv("OIDC_JWKS_URL",""),
                os.getenv("LLM_URL",""), os.getenv("LLM_API_KEY",""), os.getenv("LLM_MODEL",""),
                os.getenv("MCP_URL",""), os.getenv("MCP_TOKEN",""))
        s.validate()
        return s

    def validate(self):
        if self.auth_mode not in {"oidc", "demo"}:
            raise ValueError("AUTH_MODE must be oidc or demo")
        if self.auth_mode == "oidc":
            if not self.issuer or not self.audience or not self.jwks_url:
                raise ValueError("OIDC issuer, audience and JWKS URL are required")
            for url in (self.issuer, self.jwks_url):
                if urlparse(url).scheme != "https" or not urlparse(url).hostname:
                    raise ValueError("OIDC requires HTTPS")
        elif not self.tokens_json:
            raise ValueError("Explicit demo credentials required")
        for url in (self.llm_url, self.mcp_url):
            if url:
                p=urlparse(url)
                if p.scheme != "https" or not p.hostname or p.username or p.password:
                    raise ValueError("Integration endpoints must use HTTPS")
        if self.llm_url and not (self.llm_key and self.llm_model):
            raise ValueError("LLM API key and model required")
        if self.mcp_url and not self.mcp_token:
            raise ValueError("MCP bearer token required")
        Path(self.db).parent.mkdir(parents=True, exist_ok=True)
