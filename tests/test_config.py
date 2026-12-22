from pathlib import Path

import pytest

from gxy.config import MissingContactError, Settings


def test_defaults():
    settings = Settings.from_env({})
    assert settings.db_path == Path("data/gxy.db")
    assert settings.raw_dir == Path("data/raw")
    assert settings.ftd_path == Path("FTD_LIST_UNIQUE.txt")
    assert settings.cik_list_path == Path("CIK_LIST_FULL.txt")
    assert settings.json_dir == Path("json_data")
    assert settings.sec_contact is None


def test_environment_overrides():
    settings = Settings.from_env(
        {"GXY_DB": "/x/y.db", "GXY_SEC_CONTACT": " Demo demo@example.org ", "GXY_FTD": "/f.txt"}
    )
    assert settings.db_path == Path("/x/y.db")
    assert settings.raw_dir == Path("/x/raw")
    assert settings.ftd_path == Path("/f.txt")
    assert settings.require_contact() == "Demo demo@example.org"


@pytest.mark.parametrize("env", [{}, {"GXY_SEC_CONTACT": "   "}])
def test_missing_contact_is_explicit(env):
    with pytest.raises(MissingContactError, match="GXY_SEC_CONTACT"):
        Settings.from_env(env).require_contact()
