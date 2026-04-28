"""
ChainGuard AI — Application Configuration
Loads all settings from environment variables using pydantic-settings.

Design intent
-------------
* Only GEMINI_API_KEY is strictly required — the server will refuse to
  start without it because every AI feature depends on it.
* GOOGLE_APPLICATION_CREDENTIALS, GOOGLE_CLOUD_PROJECT, and NEWS_API_KEY
  default to empty string so the process can boot in local development
  without GCP credentials.  Individual service clients must check
  `settings.gcp_configured` / `settings.news_api_configured` before
  making calls and degrade gracefully when the values are absent.
* GEMINI_MODEL defaults to "gemini-2.5-flash" and can be overridden via
  the environment variable or .env file without touching code.
"""

from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central settings object.

    Every public attribute maps 1-to-1 with an environment variable
    (case-insensitive).  Values are read from the process environment
    first; a ``.env`` file in the working directory is used as a
    lower-priority fallback.

    Required fields
    ---------------
    None. (GEMINI_API_KEY is now optional for Vertex AI).

    Optional fields (default to empty string)
    ------------------------------------------
    GOOGLE_CLOUD_PROJECT
        GCP project ID.  Required only when Firestore, Cloud Language,
        Cloud Translate, or Vertex AI features are enabled.
    GOOGLE_APPLICATION_CREDENTIALS
        Path to a GCP service-account JSON key file, or any value
        accepted by Google's Application Default Credentials (ADC) chain.
        When empty the ADC chain runs unauthenticated; GCP calls will
        fail with a 403 and should be caught by callers.
    NEWS_API_KEY
        API key for the NewsAPI news-feed integration.  When empty the
        news-ingestion pipeline is skipped and no live feed data is
        fetched.
    GEMINI_MODEL
        Gemini model identifier used for all generative AI calls.
        Defaults to "gemini-2.5-flash".  Override in the .env file or
        shell environment to switch models without changing code.
    VERTEX_AI_LOCATION
        GCP region for Vertex AI, e.g. "us-central1".
    """

    # ------------------------------------------------------------------ #
    # Google Cloud — optional, default to empty string                    #
    # ------------------------------------------------------------------ #
    GOOGLE_CLOUD_PROJECT: str = Field(
        default="",
        description=(
            "GCP project ID used for Firestore, Vertex AI, Cloud Language, "
            "and Cloud Translate API calls.  Leave empty to disable all GCP "
            "features and run in local-only mode."
        ),
    )
    GOOGLE_APPLICATION_CREDENTIALS: str = Field(
        default="",
        description=(
            "Absolute path to a GCP service-account JSON key file.  "
            "When empty, Google client libraries fall back to the ADC "
            "chain (gcloud CLI credentials, metadata server, etc.).  "
            "GCP API calls will fail if no credentials are resolvable."
        ),
    )
    VERTEX_AI_LOCATION: str = Field(
        default="us-central1",
        description="GCP region for Vertex AI calls.",
    )

    # ------------------------------------------------------------------ #
    # External APIs                                                        #
    # ------------------------------------------------------------------ #
    GEMINI_API_KEY: Optional[str] = Field(
        default=None,
        description=(
            "API key for the Gemini generative-AI service.  "
            "Optional when using Vertex AI (uses ADC instead)."
        ),
    )
    NEWS_API_KEY: str = Field(
        default="",
        description=(
            "API key for the NewsAPI news-feed integration.  "
            "When empty, the disruption-news ingestion pipeline is "
            "disabled and only seed / manual disruption data is used."
        ),
    )

    # ------------------------------------------------------------------ #
    # Gemini model selection                                               #
    # ------------------------------------------------------------------ #
    GEMINI_MODEL: str = Field(
        default="gemini-2.5-flash",
        description=(
            "Gemini model identifier used for all generative AI calls. "
            "Defaults to 'gemini-2.5-flash'."
        ),
    )

    # ------------------------------------------------------------------ #
    # Application                                                          #
    # ------------------------------------------------------------------ #
    ENVIRONMENT: str = Field(
        default="development",
        description=(
            "Runtime environment tag: 'development', 'staging', or "
            "'production'.  Controls logging verbosity, debug flags, "
            "and whether certain safety checks are enforced."
        ),
    )
    CORS_ORIGINS: str = Field(
        default="http://localhost:3000",
        description=(
            "Comma-separated list of allowed CORS origins, e.g. "
            "'http://localhost:3000,https://chainguard.example.com'."
        ),
    )

    # ------------------------------------------------------------------ #
    # Feature Flags                                                       #
    # ------------------------------------------------------------------ #
    ENABLE_NEWS_SCHEDULER: bool = Field(
        default=False,
        description="Whether to automatically start the RSS news ingestion scheduler.",
    )
    ENABLE_GEMINI_PARSING: bool = Field(
        default=False,
        description="Whether to allow Gemini AI to parse news articles into disruptions.",
    )

    # ------------------------------------------------------------------ #
    # Field validators                                                     #
    # ------------------------------------------------------------------ #

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def _normalise_environment(cls, value: str) -> str:
        """
        Strip whitespace and lower-case the environment tag so that
        comparisons against ``'production'`` etc. are always safe,
        regardless of how the value was set in the shell or .env file.
        """
        if not isinstance(value, str):
            return value
        return value.strip().lower()

    @field_validator(
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "NEWS_API_KEY",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "VERTEX_AI_LOCATION",
        mode="before",
    )
    @classmethod
    def _strip_whitespace(cls, value: str) -> str:
        """
        Strip leading/trailing whitespace from every string credential
        and configuration value.
        """
        if isinstance(value, str):
            return value.strip()
        return value

    # ------------------------------------------------------------------ #
    # Derived properties — feature-availability flags                      #
    # ------------------------------------------------------------------ #

    @property
    def gcp_configured(self) -> bool:
        """
        Return ``True`` when both GCP fields carry non-empty values.
        """
        return bool(self.GOOGLE_CLOUD_PROJECT and self.GOOGLE_APPLICATION_CREDENTIALS)

    @property
    def news_api_configured(self) -> bool:
        """
        Return ``True`` when a NewsAPI key is present.
        """
        return bool(self.NEWS_API_KEY)

    @property
    def cors_origins_list(self) -> List[str]:
        """
        Split the comma-separated ``CORS_ORIGINS`` string into a Python
        list that FastAPI's ``CORSMiddleware`` can consume directly.
        """
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

    @property
    def is_production(self) -> bool:
        """``True`` when ``ENVIRONMENT == 'production'``."""
        return self.ENVIRONMENT == "production"

    @property
    def is_development(self) -> bool:
        """``True`` when ``ENVIRONMENT == 'development'``."""
        return self.ENVIRONMENT == "development"

    # ------------------------------------------------------------------ #
    # Pydantic-settings model configuration                                #
    # ------------------------------------------------------------------ #

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the process-lifetime ``Settings`` singleton.
    """
    return Settings()  # type: ignore[call-arg]


settings: Settings = get_settings()