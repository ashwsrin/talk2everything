from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    oci_config_file: str
    oci_profile: str
    compartment_id: str
    openai_project: str = ""  # OCI Generative AI project OCID for OpenAI-compatible Responses API (env: OPENAI_PROJECT)
    oci_conversation_store_id: str = ""  # Optional OCI conversation store id for non-OpenAI Responses API models
    region: str = "us-chicago-1"  # Default OCI region
    backend_url: str = "http://localhost:8000"  # Base URL for file_url so OCI can fetch PDFs (env: BACKEND_URL)
    cors_origins: str = "http://localhost:3001"  # Comma-separated CORS allowed origins (env: CORS_ORIGINS)
    database_url: str = "sqlite+aiosqlite:///./local_app.db"  # DB connection string (env: DATABASE_URL); restart required to change
    
    # Oracle Autonomous Database for App Persistence
    oracle_db_dsn: str = ""
    oracle_db_user: str = ""
    oracle_db_password: str = ""
    oracle_wallet_path: str = ""
    oracle_wallet_password: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


settings = Settings()
