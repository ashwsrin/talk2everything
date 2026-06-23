from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    oci_config_file: str
    oci_profile: str
    compartment_id: str
    region: str = "us-chicago-1"  # Default OCI region
    backend_url: str = "http://localhost:8000"  # Base URL for file_url so OCI can fetch PDFs (env: BACKEND_URL)
    cors_origins: str = "http://localhost:3000"  # Comma-separated CORS allowed origins (env: CORS_ORIGINS)
    database_url: str = "sqlite+aiosqlite:///./local_app.db"  # DB connection string (env: DATABASE_URL); restart required to change
    
    # Oracle Autonomous Database for App Persistence
    oracle_db_dsn: str = ""
    oracle_db_user: str = ""
    oracle_db_password: str = ""
    oracle_wallet_path: str = ""
    oracle_wallet_password: str | None = None

    # NL2SQL full-result export settings
    nl2sql_export_enabled: bool = True
    nl2sql_export_region: str = "ap-hyderabad-1"
    nl2sql_export_bucket: str = "talk2everything"
    nl2sql_export_namespace: str = ""
    nl2sql_export_object_prefix: str = "nl2sql-exports"
    nl2sql_export_retention_days: int = 7
    nl2sql_export_package_owner: str = "NL2SQL"
    nl2sql_export_credential_name: str = "OCI$RESOURCE_PRINCIPAL"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


settings = Settings()
