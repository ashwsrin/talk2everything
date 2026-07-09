from app.app_settings import DEFAULTS, KEYS
from app.api import AppSettingsUpdate, _setting_enabled


def test_nl2sql_right_panel_is_registered_and_disabled_by_default():
    assert "nl2sql_right_panel_enabled" in KEYS
    assert DEFAULTS["nl2sql_right_panel_enabled"]() == "false"
    assert _setting_enabled(DEFAULTS["nl2sql_right_panel_enabled"](), True) is False


def test_nl2sql_right_panel_setting_accepts_explicit_opt_in():
    payload = AppSettingsUpdate(nl2sql_right_panel_enabled=True)

    assert payload.model_dump(exclude_unset=True) == {"nl2sql_right_panel_enabled": True}
