"""Configuration lue dans l'environnement, sans effet de bord à l'import."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class MissingContactError(RuntimeError):
    """Le contact exigé par la SEC n'est pas configuré."""

    def __init__(self) -> None:
        super().__init__(
            "Contact SEC absent : définissez la variable d'environnement GXY_SEC_CONTACT "
            "(un nom et une adresse de contact) avant toute requête vers EDGAR."
        )


@dataclass(frozen=True)
class Settings:
    db_path: Path = Path("data/gxy.db")
    sec_contact: str | None = None
    ftd_path: Path = Path("FTD_LIST_UNIQUE.txt")
    cik_list_path: Path = Path("CIK_LIST_FULL.txt")
    json_dir: Path = Path("json_data")

    @property
    def raw_dir(self) -> Path:
        """Cache des rapports bruts, à côté de la base."""
        return self.db_path.parent / "raw"

    def require_contact(self) -> str:
        if not self.sec_contact:
            raise MissingContactError
        return self.sec_contact

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        return cls(
            db_path=Path(env.get("GXY_DB") or cls.db_path),
            sec_contact=(env.get("GXY_SEC_CONTACT") or "").strip() or None,
            ftd_path=Path(env.get("GXY_FTD") or cls.ftd_path),
        )
