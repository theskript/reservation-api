import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATABASE_URL = "sqlite:///./reservations.db"
DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    hold_minutes: int = 10
    auto_migrate: bool = False
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR
    cors_origins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.hold_minutes < 1:
            raise ValueError("HOLD_MINUTES must be at least 1")

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        migrations_dir = env.get("MIGRATIONS_DIR")
        return cls(
            database_url=env.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
            hold_minutes=int(env.get("HOLD_MINUTES") or 10),
            auto_migrate=_flag(env.get("AUTO_MIGRATE")),
            migrations_dir=Path(migrations_dir) if migrations_dir else DEFAULT_MIGRATIONS_DIR,
            cors_origins=tuple(o.strip() for o in (env.get("CORS_ORIGINS") or "").split(",") if o.strip()),
        )
