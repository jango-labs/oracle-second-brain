"""launchd service definitions (user LaunchAgents). One plist per service; no wrapper scripts, no inter-service start order.

Each service retries on its own (KeepAlive + ThrottleInterval), so a missing dependency causes a slow retry, not a boot loop.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings

LABEL_PREFIX = "com.jango."


@dataclass
class Service:
    name: str
    args: list[str]
    description: str
    port: int | None = None
    env: dict[str, str] = field(default_factory=dict)
    keepalive: bool = True
    start_interval: int | None = None       # periodic job instead of a daemon
    cwd: str | None = None

    @property
    def label(self) -> str:
        return LABEL_PREFIX + self.name


def definitions(s: Settings) -> dict[str, Service]:
    brain = s.root / "apps" / "brain"
    py = str(brain / ".venv" / "bin" / "jangobrain")
    base_env = {"JANGO_ROOT": str(s.root), "PATH": f"{s.root}/bin:/usr/bin:/bin:/usr/sbin:/sbin"}
    ollama_dir = s.root / "ollama"
    svc = {
        "ollama": Service("ollama", [str(ollama_dir / "ollama"), "serve"], "Local model runtime (loopback only)", 11434,
                          env={**base_env, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": str(s.models_dir / "ollama"),
                               "OLLAMA_KEEP_ALIVE": "2m",          # unload idle models after 2 minutes
                               "OLLAMA_MAX_LOADED_MODELS": "2", "OLLAMA_NUM_PARALLEL": "1",
                               "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}),
        "brain-api": Service("brain-api", [py, "serve"], "Personal Brain API", s.api.port, env=base_env, cwd=str(brain)),
        "brain-worker": Service("brain-worker", [py, "worker"], "Personal Brain background worker", None, env=base_env,
                                cwd=str(brain)),
        "jango-ai": Service("jango-ai", [str(s.root / "apps" / "jango-ai" / "run.sh")], "Jango AI web app", 8720,
                            env={**base_env, "PORT": "8720", "HOSTNAME": "127.0.0.1"}, cwd=str(s.root / "apps" / "jango-ai")),
        "mirror": Service("mirror", [py, "backup", "mirror"], "Nightly copy to the NAS (04:15)", None, env=base_env, keepalive=False, start_interval=86400, cwd=str(brain)),
        "snapshot": Service("snapshot", [py, "backup", "snapshot", "--verify"], "Daily snapshot of Brain data (03:30)", None, env=base_env,
                            keepalive=False, start_interval=86400, cwd=str(brain)),
    }
    return svc


def plist_for(svc: Service, s: Settings) -> dict:
    d: dict = {"Label": svc.label, "ProgramArguments": svc.args, "EnvironmentVariables": svc.env,
               "StandardOutPath": str(s.logs_dir / f"{svc.name}.launchd.log"),
               "StandardErrorPath": str(s.logs_dir / f"{svc.name}.launchd.log"),
               "ProcessType": "Background" if svc.name in ("snapshot", "mirror") else "Interactive"}
    if svc.cwd:
        d["WorkingDirectory"] = svc.cwd
    if svc.start_interval:
        d["StartCalendarInterval"] = {"Hour": 4, "Minute": 15} if svc.name == "mirror" else {"Hour": 3, "Minute": 30}      # daily, quiet hour; launchd runs it on wake if the Mac was asleep
        d["RunAtLoad"] = False
    else:
        d["RunAtLoad"] = True
        d["KeepAlive"] = svc.keepalive
        d["ThrottleInterval"] = 30           # at most one restart per 30 s: no boot loops
    return d


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path(svc: Service) -> Path:
    return agents_dir() / f"{svc.label}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:                     # not macOS: report "not loaded" instead of failing
        return subprocess.CompletedProcess(["launchctl", *args], 127, "", "launchctl is not available (macOS only)")


def install(svc: Service, s: Settings, start: bool = True) -> Path:
    p = plist_path(svc)
    p.parent.mkdir(parents=True, exist_ok=True)
    (s.models_dir / "ollama").mkdir(parents=True, exist_ok=True)
    s.logs_dir.mkdir(parents=True, exist_ok=True)
    data = plistlib.dumps(plist_for(svc, s))
    if p.exists() and p.read_bytes() == data and is_loaded(svc):
        return p
    if is_loaded(svc):
        _launchctl("bootout", f"{_domain()}/{svc.label}")
        for _ in range(40):                       # bootout is asynchronous: wait until launchd has really unloaded it
            if not is_loaded(svc):
                break
            time.sleep(0.25)
    p.write_bytes(data)
    if start:
        err = ""
        for _ in range(6):
            r = _launchctl("bootstrap", _domain(), str(p))
            if r.returncode == 0 or "already" in r.stderr.lower():
                return p
            err = r.stderr.strip()
            time.sleep(1.0)
        raise RuntimeError(f"launchctl bootstrap {svc.name}: {err}")
    return p


def uninstall(svc: Service) -> None:
    _launchctl("bootout", f"{_domain()}/{svc.label}")
    plist_path(svc).unlink(missing_ok=True)


def is_loaded(svc: Service) -> bool:
    return _launchctl("print", f"{_domain()}/{svc.label}").returncode == 0


def restart(svc: Service) -> None:
    _launchctl("kickstart", "-k", f"{_domain()}/{svc.label}")


def status(svc: Service) -> dict:
    r = _launchctl("print", f"{_domain()}/{svc.label}")
    if r.returncode != 0:
        return {"service": svc.name, "installed": plist_path(svc).exists(), "loaded": False}
    out = r.stdout
    pid = None
    state = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("pid ="):
            pid = int(line.split("=")[1])
        if line.startswith("state ="):
            state = line.split("=")[1].strip()
    return {"service": svc.name, "installed": True, "loaded": True, "state": state, "pid": pid, "port": svc.port}
