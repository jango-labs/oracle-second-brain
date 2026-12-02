"""Configuration loading.

Precedence (lowest to highest): built-in defaults, <root>/config/brain.yaml,
JANGO_* environment variables. Secrets never live here; see secrets.py.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ApiSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(8710, ge=1024, le=65535)
    max_upload_mb: int = Field(500, ge=1, le=5000)

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        # Phase 1 rule: never listen beyond localhost. Remote access is a
        # later, explicit step (Tailscale Serve in front of loopback).
        if v not in LOOPBACK_HOSTS:
            raise ValueError(f"api.host must be loopback ({sorted(LOOPBACK_HOSTS)}), got {v!r}")
        return v


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str = "INFO"
    max_bytes: int = Field(5_000_000, ge=10_000)
    backup_count: int = Field(5, ge=1, le=50)

    @field_validator("level")
    @classmethod
    def _level(cls, v: str) -> str:
        v = v.upper()
        if v not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError(f"invalid log level {v!r}")
        return v


class WorkerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    poll_interval_seconds: float = Field(1.0, gt=0)
    heartbeat_interval_seconds: float = Field(5.0, gt=0)
    heartbeat_stale_after_seconds: float = Field(30.0, gt=0)
    stale_job_seconds: float = Field(900.0, gt=0)
    max_attempts: int = Field(3, ge=1)
    inbox_scan_interval_seconds: float = Field(60.0, ge=5)
    mail_poll_interval_seconds: float = Field(600.0, ge=30)
    index_sync_interval_seconds: float = Field(300.0, ge=5)    # picks up edits made directly in Obsidian
    retry_backoff_seconds: float = Field(30.0, ge=0)


class AISettings(BaseModel):
    """Changing the local model is a config change: set ai.chat_model (and restart the worker/API)."""
    model_config = ConfigDict(extra="forbid")

    provider: str = "local"                       # local | fake | claude_desktop_mcp | future_claude_api | future_other
    base_url: str = "http://127.0.0.1:11434"
    chat_model: str = "gemma4:e4b"
    embed_model: str = "nomic-embed-text"
    num_ctx: int = Field(8192, ge=1024)
    keep_alive: str = "2m"                        # unload idle models quickly (16 GB machine)
    request_timeout_seconds: float = Field(300.0, gt=0)
    temperature: float = Field(0.0, ge=0, le=2)
    embed_batch_size: int = Field(16, ge=1, le=128)
    allow_external: bool = False                  # cloud providers stay off unless explicitly enabled
    # Calibrated on real nomic-embed-text distances (docs/BENCHMARKS.md): relevant queries' best hit <= 0.37, unrelated queries' best >= 0.45.
    max_semantic_distance: float = Field(0.42, gt=0, lt=2)
    semantic_band: float = Field(0.18, gt=0, lt=2)    # also drop hits farther than best + band (removes weak tail matches)


class ProcessingSettings(BaseModel):
    """Knowledge-processor policy. Conservative by default: only high-confidence, non-conflicting, non-consequential facts auto-write."""
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    auto_threshold: float = Field(0.8, ge=0, le=1)
    window_chars: int = Field(5500, ge=1000)
    max_windows: int = Field(10, ge=1)
    my_names: list[str] = []                        # your own names: you are never proposed as a 'person' and your own ticket/frequent-flyer numbers are not recorded
    min_facts_new_person: int = Field(2, ge=1)      # people are only proposed when a document is substantially about them (never you, the addressee)
    min_facts_new_entity: int = Field(2, ge=1)    # a new note needs real substance; trivia stays findable through the source's own chunks
    version: str = "proc-1"


class EmailAccount(BaseModel):
    """Read-only mailbox. The app password lives in the Keychain (secret name email_password_<name>), never here."""
    model_config = ConfigDict(extra="forbid")

    name: str
    provider: str = "imap"                        # gmail | yahoo | imap
    user: str
    host: str | None = None
    port: int = 993
    mailboxes: list[str] = ["INBOX"]
    allowed_senders: list[str] = []               # REQUIRED for a forwarding mailbox: only mail from these addresses (your own) is ever saved
    accept_other_senders: bool = False            # True = also save mail from anyone that YOU moved into the folder by hand (the folder is your deliberate act)
    require_authentication: bool = True           # also require the receiving server's anti-spoofing result (DMARC, or SPF+DKIM) to be a pass
    capture_mailbox: str | None = None            # a Gmail label / IMAP folder the Brain watches (read-only); everything in it is saved to the Second Brain


class CalendarSource(BaseModel):
    """Read-only calendar. kind=ics_file uses `path`; kind=ics_url reads the secret feed URL from the Keychain (calendar_url_<name>)."""
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str = "ics_url"
    path: str | None = None


class PhotoVaultSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    base_url: str = "http://127.0.0.1:8740"


class ConnectorSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: list[EmailAccount] = []
    calendars: list[CalendarSource] = []
    photovault: PhotoVaultSettings = PhotoVaultSettings()
    live_search_timeout_seconds: float = 8.0


class BackupSettings(BaseModel):
    """Off-machine copy (NAS). mirror_dir is a folder ON the NAS share, e.g. /Volumes/Backup."""
    model_config = ConfigDict(extra="forbid")

    mirror_dir: str | None = None
    mirror_url: str | None = None          # e.g. smb://nas.local/Backup : mounted with your Keychain login if not mounted
    max_gb: float = Field(100.0, gt=0)      # cap for a SHARED NAS: the backup folder will never grow beyond this
    require_mount: bool = True             # refuse to write unless mirror_dir is a different disk (never fill the Mac by mistake)


class PathsSettings(BaseModel):
    """Optional overrides. Large source storage may live on external storage; never moved automatically."""
    model_config = ConfigDict(extra="forbid")

    snapshots_dir: str | None = None
    sources_dir: str | None = None
    models_dir: str | None = None


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: Path
    api: ApiSettings = ApiSettings()
    logging: LoggingSettings = LoggingSettings()
    worker: WorkerSettings = WorkerSettings()
    paths: PathsSettings = PathsSettings()
    ai: AISettings = AISettings()
    processing: ProcessingSettings = ProcessingSettings()
    connectors: ConnectorSettings = ConnectorSettings()
    backup: BackupSettings = BackupSettings()

    # ---- derived paths (all under root; moving large sources is a later,
    # explicit, configurable decision) ----
    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def config_file(self) -> Path:
        return self.config_dir / "brain.yaml"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def temp_dir(self) -> Path:
        return self.root / "temp"

    @property
    def brain_dir(self) -> Path:
        return self.root / "brain"

    @property
    def vault_dir(self) -> Path:
        """The real, dedicated Personal Brain vault (Obsidian-compatible)."""
        return self.brain_dir / "vault" / "Personal-Brain"

    @property
    def sources_dir(self) -> Path:
        return Path(self.paths.sources_dir).expanduser() if self.paths.sources_dir else self.brain_dir / "sources"

    @property
    def protected_dir(self) -> Path:
        return self.brain_dir / "protected"

    @property
    def snapshots_dir(self) -> Path:
        return Path(self.paths.snapshots_dir).expanduser() if self.paths.snapshots_dir else self.brain_dir / "snapshots"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def models_dir(self) -> Path:
        return Path(self.paths.models_dir).expanduser() if self.paths.models_dir else self.root / "models"

    @property
    def test_vault_dir(self) -> Path:
        return self.brain_dir / "test-vault"

    @property
    def data_dir(self) -> Path:
        return self.brain_dir / "data"

    @property
    def sqlite_dir(self) -> Path:
        return self.data_dir / "sqlite"

    @property
    def db_path(self) -> Path:
        return self.sqlite_dir / "brain.db"

    def ensure_runtime_dirs(self) -> None:
        """Create the directories the services write to. Never touches vault/sources."""
        for d in (self.logs_dir, self.temp_dir, self.sqlite_dir):
            d.mkdir(parents=True, exist_ok=True)


def default_root(env: Mapping[str, str] = os.environ) -> Path:
    return Path(env.get("JANGO_ROOT") or Path.home() / "JangoAI").expanduser()


def load_settings(
    root: Path | None = None,
    env: Mapping[str, str] = os.environ,
) -> Settings:
    root = (root or default_root(env)).expanduser()
    data: dict = {}
    cfg = Path(env["JANGO_CONFIG"]) if env.get("JANGO_CONFIG") else root / "config" / "brain.yaml"
    if cfg.is_file():
        loaded = yaml.safe_load(cfg.read_text()) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{cfg}: top level must be a mapping")
        data = loaded
    data.pop("root", None)  # root is decided by environment/CLI, not by a file inside it

    def section(name: str) -> dict:
        data.setdefault(name, {})
        return data[name]

    if env.get("JANGO_API_HOST"):
        section("api")["host"] = env["JANGO_API_HOST"]
    if env.get("JANGO_API_PORT"):
        section("api")["port"] = int(env["JANGO_API_PORT"])
    if env.get("JANGO_LOG_LEVEL"):
        section("logging")["level"] = env["JANGO_LOG_LEVEL"]

    return Settings(root=root, **data)


DEFAULT_CONFIG_YAML = """\
# Jango Brain configuration. Secrets do NOT go in this file (use the Keychain).
api:
  host: 127.0.0.1   # must be loopback in Phase 1
  port: 8710
logging:
  level: INFO
  max_bytes: 5000000
  backup_count: 5
worker:
  poll_interval_seconds: 1.0
  max_attempts: 3
  retry_backoff_seconds: 30
"""
