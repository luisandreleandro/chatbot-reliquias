"""Configuración tipada de la aplicación (pydantic-settings).

Todas las variables se documentan en `docs/05_ENTORNO_DOCKER.md §1`.
Los valores secretos se declaran como `SecretStr` para evitar que se impriman
accidentalmente en logs o trazas.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Claves de configuración que nunca deben registrarse en logs.
SECRET_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "DATABASE_CHK_URL",
        "AZURE_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "JWT_KEY",
        "POSTGRES_PASSWORD",
        "PG_DSN",
        "QDRANT_API_KEY",
    }
)


def _split_csv(value: object) -> object:
    """Convierte `"a, b"` en `["a", "b"]`; deja pasar listas ya construidas."""
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    """Configuración efectiva del servicio."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --------------------------------------------------------- entorno
    env: Literal["dev", "prod"] = "dev"
    log_level: str = "INFO"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:4200"]
    )

    # ------------------------------------------------ SQL Server (negocio)
    database_chk_url: SecretStr = SecretStr("")
    # Override opcional del parámetro `driver` de la URL (D18). Por defecto, el mismo nombre
    # en Windows y en el contenedor (`Dockerfile`), así que no suele hacer falta cambiarlo.
    odbc_driver: str = "ODBC Driver 18 for SQL Server"
    sql_timeout_seconds: int = 15
    formitem_cache_seconds: int = 30
    max_rows: int = 200

    # ------------------------------------------------- Azure OpenAI (LLM)
    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_api_version: str = "2024-12-01-preview"
    azure_openai_deployment_name: str = ""
    azure_openai_model: str = ""
    #: Timeout por llamada al modelo y reintentos ante 429/5xx/timeouts (T3.3).
    llm_timeout_seconds: int = 60
    llm_max_retries: int = 3
    #: Esfuerzo de razonamiento del deployment (verificado en D8). Vacío = no enviarlo.
    llm_reasoning_effort: str = "low"
    #: Temperatura. `None` = no enviarla: el deployment actual **rechaza** cualquier valor
    #: distinto del 1 por defecto (D40).
    llm_temperature: float | None = None

    # ---------------------------------------------- embeddings (memoria)
    openai_api_key: SecretStr | None = None
    embeddings_model_name: str = "text-embedding-3-small"
    embeddings_vector_size: int = 1536

    # ------------------------------------------------------- autenticación
    jwt_key: SecretStr = SecretStr("")
    jwt_issuer: str = "https://formufacil.com"
    jwt_audience: str = "FormufacilCollector"
    auth_disabled: bool = False
    dev_username: str = "mleandro@hypergis.pe"
    #: En modo dev (`AUTH_DISABLED`), concede el rol de administrador del contexto (T10.4).
    dev_admin: bool = False

    # -------------------------------------------------------- PostgreSQL
    postgres_user: str = "chatbot"
    postgres_password: SecretStr = SecretStr("chatbot")
    postgres_db: str = "chatbot"
    pg_dsn: SecretStr = SecretStr("postgresql+asyncpg://chatbot:chatbot@localhost:5432/chatbot")

    # ------------------------------------------------------------ Qdrant
    vector_enabled: bool = True
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None

    # ------------------------------------------------------- catálogo/memoria
    catalog_ttl_seconds: int = 600
    #: Adelantar el catálogo de los usuarios conocidos al arrancar (T4.6). El primer
    #: `buscar_campo` en frío ronda los 7 s; con la caché tibia, milisegundos.
    prewarm_enabled: bool = True
    #: Cuántos usuarios se precalientan (los que ya han usado el bot, por orden alfabético).
    prewarm_usuarios: int = 10
    fuzzy_threshold: int = 80
    history_turns: int = 8
    history_tokens_budget: int = 6000
    session_idle_minutes: int = 30
    #: Cada cuántos minutos corre el mantenimiento en segundo plano (T8.6): cierra las sesiones
    #: inactivas (resumen y preferencias hacia la memoria de largo plazo) y purga los artefactos
    #: caducados. `0` lo desactiva.
    maintenance_minutes: int = 30
    memory_enabled: bool = True
    memory_top_k: int = 5
    #: Similitud mínima (coseno) para aceptar un resultado del índice vectorial: por debajo, la
    #: memoria más cercana puede no tener nada que ver con la pregunta y solo ensucia el prompt.
    memory_min_score: float = 0.35
    #: Catálogo semántico de campos (Fase 6): índice vectorial para resolver cómo nombra el
    #: usuario un campo cuando la búsqueda difusa no llega. Si está apagado (o no hay
    #: embeddings/Qdrant), `buscar_campo` sigue funcionando con la búsqueda difusa de siempre.
    catalog_semantic_enabled: bool = True
    #: Similitud mínima (coseno) para aceptar un campo del índice: por debajo, el más parecido
    #: puede no tener nada que ver con la pregunta y es peor que no proponer nada.
    catalog_semantic_min_score: float = 0.45
    #: Campos que se piden al índice semántico en cada búsqueda.
    catalog_semantic_top_k: int = 8
    #: Cuántos textos se embeben por llamada al indexar un formulario.
    catalog_semantic_batch: int = 64
    tools_enabled: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["data", "memory", "chart"]
    )

    # ------------------------------------- contexto de negocio por formulario
    #: Presupuesto (caracteres) del bloque de reglas/asunciones del formulario en el prompt
    #: (Fase 10, RF-25/D78). `0` = no añadirlo nunca. Se paga en **cada** llamada al modelo.
    contexto_max_caracteres: int = 1500

    # -------------------------------------------------------- agente/artefactos
    max_tool_iterations: int = 8
    #: Peticiones por minuto y usuario (o por IP si no hay token). `0` desactiva la cuota.
    rate_limit_per_minute: int = 30
    #: Tope del cuerpo de una petición. El contrato del chat admite 2000 caracteres, así que
    #: 64 KB deja margen de sobra y evita que un cuerpo enorme llegue a memoria (T4.5).
    max_body_bytes: int = 65_536
    artifacts_dir: Path = Path("./data/artifacts")
    artifact_ttl_hours: int = 24

    @field_validator("cors_origins", "tools_enabled", mode="before")
    @classmethod
    def _parse_csv(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _guard_production(self) -> Settings:
        """Impide configuraciones peligrosas en producción (04_SEGURIDAD §2)."""
        if self.env == "prod" and self.auth_disabled:
            raise ValueError("AUTH_DISABLED=true no está permitido con ENV=prod")
        return self

    @property
    def is_dev(self) -> bool:
        """`True` si el servicio corre en modo desarrollo."""
        return self.env == "dev"

    @property
    def cors_origins_list(self) -> list[str]:
        """Orígenes permitidos para CORS."""
        return list(self.cors_origins)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la configuración (cacheada para todo el proceso)."""
    return Settings()
