import pytest
from pydantic import ValidationError

from tribbo.core.config import Settings


def test_secrets_are_hidden_when_printed(settings: Settings):
    assert "clave" not in repr(settings)
    assert "s" * 48 not in repr(settings)


def test_validation_errors_do_not_show_values(settings: Settings):
    values = settings.model_dump() | {"discord_guild_id": "valor-privado"}
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **values)
    assert "discord_guild_id" in str(error.value)
    assert "valor-privado" not in str(error.value)


@pytest.mark.parametrize("environment", [None, "prod"])
def test_environment_must_be_explicit(settings: Settings, monkeypatch, environment):
    """Un valor supuesto podría tratar producción como desarrollo."""
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    values = settings.model_dump(exclude={"environment"})
    if environment:
        values["environment"] = environment
    with pytest.raises(ValidationError, match="environment"):
        Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    "changes",
    [
        {"session_secret": ""},
        {"internal_api_token": "corta"},
        {"database_url": "postgresql+asyncpg://u:cla@ve:privada@localhost/x"},
        {"discord_admin_role_id": 2},  # el ID del servidor: @everyone
        {"discord_mod_role_id": 2},
        {"discord_stream_alerts_role_id": 4},  # el botón de avisos daría moderación
        {"discord_stream_alerts_role_id": 5},
    ],
)
def test_unsafe_settings_are_rejected_without_showing_them(settings: Settings, changes: dict):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **(settings.model_dump() | changes))
    assert "privada" not in str(error.value)
