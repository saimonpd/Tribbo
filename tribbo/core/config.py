"""Configuración del proyecto. Es el único sitio que lee .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        extra="ignore",
        frozen=True,
        # Sin esto, un error de validación enseñaría el valor, que puede ser una clave.
        hide_input_in_errors=True,
    )

    environment: Literal["development", "production"]

    discord_bot_token: SecretStr
    discord_client_id: int
    discord_client_secret: SecretStr
    discord_redirect_uri: str
    discord_guild_id: int
    discord_admin_role_id: int
    discord_mod_role_id: int
    discord_sub_role_id: int
    discord_stream_alerts_role_id: int

    twitch_client_id: str
    twitch_client_secret: SecretStr
    twitch_channel: str

    database_url: SecretStr

    # Una clave vacía o corta permitiría falsificar sesiones de admin.
    session_secret: SecretStr = Field(min_length=32)
    internal_api_token: SecretStr = Field(min_length=32)
    api_base_url: str

    @field_validator("database_url")
    @classmethod
    def check_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            make_url(value.get_secret_value())
        except Exception:  # el error original puede incluir parte de la contraseña
            raise ValueError("no es una dirección de base de datos válida") from None
        return value

    @model_validator(mode="after")
    def check_roles(self) -> Self:
        # El ID del servidor es también el del rol @everyone: daría acceso a todo el mundo.
        if self.discord_guild_id in {self.discord_admin_role_id, self.discord_mod_role_id}:
            raise ValueError("los roles de admin y moderación no pueden ser el ID del servidor")
        # El rol de avisos se lo pone cualquiera con un botón.
        if self.discord_stream_alerts_role_id in {
            self.discord_guild_id,
            self.discord_admin_role_id,
            self.discord_mod_role_id,
            self.discord_sub_role_id,
        }:
            raise ValueError("el rol de avisos no puede tener otro uso")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
