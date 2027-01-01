import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    token: str
    instance: str
    image: str = "docs-medic-sandbox:local"
    max_age_s: int = 900
    max_sandboxes: int = 3
    host: str = "0.0.0.0"
    port: int = 8300

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("RUNNER_TOKEN", "").strip()
        if not token:
            raise SystemExit("RUNNER_TOKEN is empty; refusing to start")
        instance = os.environ.get("DOCS_MEDIC_INSTANCE", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", instance):
            raise SystemExit("DOCS_MEDIC_INSTANCE must be 1-64 characters of A-Za-z0-9_.-")
        return cls(
            token=token,
            instance=instance,
            image=os.environ.get("SANDBOX_IMAGE", cls.image),
            max_age_s=int(os.environ.get("SANDBOX_MAX_AGE_S", cls.max_age_s)),
            max_sandboxes=int(os.environ.get("MAX_SANDBOXES", cls.max_sandboxes)),
            host=os.environ.get("RUNNER_HOST", cls.host),
            port=int(os.environ.get("RUNNER_PORT", cls.port)),
        )
