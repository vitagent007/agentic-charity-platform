import os
from dataclasses import dataclass, field
from importlib.util import find_spec

ALL_MODULES = ["intake", "registry", "assessment", "mandates", "decisions"]


def _list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass
class Settings:
    secret_key: str = ""
    org_name: str = "My Charity"
    base_url: str = "http://localhost:8000"
    cookie_secure: bool = False
    currency: str = "USD"
    mode: str = "shadow"
    modules: list[str] = field(default_factory=lambda: list(ALL_MODULES))
    database_url: str = "sqlite:///./data/agentic-charity.db"
    data_dir: str = "./data"
    legal_check_countries: list[str] = field(default_factory=list)
    peers: list[str] = field(default_factory=list)
    # Who runs the application chat: "guided" (fixed questions, no AI service) or "claude".
    agent: str = "guided"
    agent_model: str = "claude-opus-5-6"
    agent_daily_limit: int = 1000
    anchor: str = "none"
    chain_rpc: str = ""
    chain_id: int = 84532
    chain_private_key: str = ""
    eas_address: str = "0x4200000000000000000000000000000000000021"
    eas_schema_registry: str = "0x4200000000000000000000000000000000000020"

    def __post_init__(self):
        if self.mode not in ("shadow", "live"):
            raise ValueError("AGENTIC_CHARITY_MODE must be 'shadow' or 'live'")
        if self.anchor not in ("none", "eas"):
            raise ValueError("AGENTIC_CHARITY_ANCHOR must be 'none' or 'eas'")
        if self.agent not in ("guided", "claude"):
            raise ValueError("AGENTIC_CHARITY_AGENT must be 'guided' or 'claude'")
        if self.agent == "claude" and find_spec("anthropic") is None:
            raise ValueError("AGENTIC_CHARITY_AGENT=claude needs the extra package: pip install 'agentic-charity[claude]'")
        if len(self.secret_key) < 32:
            raise ValueError("AGENTIC_CHARITY_SECRET_KEY must be at least 32 characters (openssl rand -hex 32)")

    @classmethod
    def from_env(cls) -> "Settings":
        values = {}
        for name, spec in cls.__dataclass_fields__.items():
            raw = os.environ.get("AGENTIC_CHARITY_" + name.upper())
            if raw is None:
                continue
            if name in ("modules", "legal_check_countries", "peers"):
                values[name] = _list(raw)
            elif name == "cookie_secure":
                values[name] = raw.lower() in ("1", "true", "yes")
            elif name in ("chain_id", "agent_daily_limit"):
                values[name] = int(raw)
            else:
                values[name] = raw
        return cls(**values)
