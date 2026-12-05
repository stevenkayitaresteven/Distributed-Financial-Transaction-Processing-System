from shared.utilities.config import ServiceSettings, load_settings


def test_code_defaults_apply_when_environment_is_silent(monkeypatch):
    monkeypatch.delenv("SERVICE_NAME", raising=False)
    monkeypatch.delenv("DB_SCHEMA", raising=False)
    settings = load_settings(service_name="ledger-service", db_schema="ledger")
    assert settings.service_name == "ledger-service"
    assert settings.db_schema == "ledger"


def test_environment_overrides_code_defaults(monkeypatch):
    monkeypatch.setenv("DB_SCHEMA", "ledger_v2")
    monkeypatch.setenv("DB_POOL_SIZE", "20")
    settings = load_settings(service_name="ledger-service", db_schema="ledger")
    assert settings.db_schema == "ledger_v2"
    assert settings.db_pool_size == 20


def test_diagnostics_are_off_unless_enabled(monkeypatch):
    monkeypatch.delenv("DIAGNOSTICS_ENABLED", raising=False)
    assert ServiceSettings().diagnostics_enabled is False
    monkeypatch.setenv("DIAGNOSTICS_ENABLED", "true")
    assert ServiceSettings().diagnostics_enabled is True


def test_subclass_settings_are_returned(monkeypatch):
    from services.api_gateway.app.config import GatewaySettings

    monkeypatch.setenv("ACCOUNT_SERVICE_URL", "http://accounts.internal:8000/")
    settings = load_settings(GatewaySettings, service_name="api-gateway")
    assert isinstance(settings, GatewaySettings)
    # trailing slashes are normalised so URL joins never produce "//v1"
    assert settings.service_urls()["account-service"] == "http://accounts.internal:8000"
