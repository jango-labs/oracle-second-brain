"""Data-driven object-type schemas. A new type is a new YAML file; no code change needed."""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import BASE_KEYS

FIELD_TYPES = {"string", "text", "date", "number", "bool", "enum", "list", "ref", "refs"}
BUILTIN_DIR = Path(__file__).parent / "builtin_schemas"


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = "string"
    values: list[str] = []
    description: str | None = None

    @field_validator("values", mode="before")
    @classmethod
    def _values_are_text(cls, v):
        # YAML reads bare yes/no/on/off as booleans; fail with a useful message instead.
        if isinstance(v, list) and any(isinstance(x, bool) for x in v):
            raise ValueError("enum values contain booleans - quote yes/no/on/off in the YAML")
        return v

    @field_validator("type")
    @classmethod
    def _t(cls, v: str) -> str:
        if v not in FIELD_TYPES:
            raise ValueError(f"unknown field type {v!r}; allowed: {sorted(FIELD_TYPES)}")
        return v


class TypeSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    folder: str
    id_prefix: str = Field(pattern=r"^[a-z][a-z0-9]*$")
    description: str = ""
    required: list[str] = []
    fields: dict[str, FieldDef | str] = {}

    def field_defs(self) -> dict[str, FieldDef]:
        return {k: (v if isinstance(v, FieldDef) else FieldDef(type=v)) for k, v in self.fields.items()}

    def model_post_init(self, _ctx) -> None:
        defs = self.field_defs()
        clash = set(defs) & set(BASE_KEYS)
        if clash:
            raise ValueError(f"{self.type}: fields collide with base keys: {sorted(clash)}")
        for name, d in defs.items():
            if d.type == "enum" and not d.values:
                raise ValueError(f"{self.type}.{name}: enum needs values")
        missing = set(self.required) - set(defs)
        if missing:
            raise ValueError(f"{self.type}: required fields not defined: {sorted(missing)}")


class SchemaRegistry:
    def __init__(self, schemas: dict[str, TypeSchema]):
        self.schemas = schemas

    @classmethod
    def from_dir(cls, path: Path) -> SchemaRegistry:
        schemas: dict[str, TypeSchema] = {}
        prefixes: dict[str, str] = {}
        for f in sorted(path.glob("*.yaml")):
            s = TypeSchema.model_validate(yaml.safe_load(f.read_text()))
            if s.type in schemas:
                raise ValueError(f"duplicate type {s.type!r} ({f.name})")
            if s.id_prefix in prefixes:
                raise ValueError(f"id_prefix {s.id_prefix!r} used by {prefixes[s.id_prefix]} and {s.type}")
            schemas[s.type] = s
            prefixes[s.id_prefix] = s.type
        return cls(schemas)

    def get(self, type_: str) -> TypeSchema | None:
        return self.schemas.get(type_)

    def types(self) -> list[str]:
        return sorted(self.schemas)

    def type_for_prefix(self, prefix: str) -> str | None:
        for t, s in self.schemas.items():
            if s.id_prefix == prefix:
                return t
        return None


# ---------- value checking ----------
def check_value(d: FieldDef, v) -> str | None:
    """Return an error message or None."""
    t = d.type
    if t in ("string", "text", "ref"):
        return None if isinstance(v, str) else "expected text"
    if t == "date":
        if isinstance(v, (date, datetime)):
            return None
        try:
            date.fromisoformat(str(v))
            return None
        except ValueError:
            return "expected an ISO date (YYYY-MM-DD)"
    if t == "number":
        return None if isinstance(v, (int, float)) and not isinstance(v, bool) else "expected a number"
    if t == "bool":
        return None if isinstance(v, bool) else "expected true/false"
    if t == "enum":
        return None if v in d.values else f"must be one of {d.values}"
    if t in ("list", "refs"):
        if not isinstance(v, list):
            return "expected a list"
        if t == "refs" and not all(isinstance(x, str) for x in v):
            return "expected a list of object ids"
        return None
    return None


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "untitled"
