from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI Model
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: str = ""
    ai_model: str = "gpt-4o-mini"
    ai_temperature: float = 0.3
    ai_max_tokens: int = 500
    ai_max_tokens_deep: int = 8192
    ai_timeout: int = 60

    # Vision Model for OCS v2 image/formula questions (optional; falls back to AI_* if empty)
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model: str = ""
    vision_max_images: int = 8

    # Web Search (DeepSeek Search API)
    web_search: bool = True
    deepseek_search_api_key: str = ""
    deepseek_search_base_url: str = "https://api.deepseek.com/v1/tools/search"
    deepseek_search_count: int = 5
    deepseek_search_min_score: float = 1.0
    deepseek_search_timeout: int = 15
    deepseek_search_need_content: bool = False

    # OCS Answer Formatting
    answer_separator: str = "#"

    # Network (optional proxy & automatic DoH DNS fallback when OS port-53 DNS fails)
    proxy_url: str = ""
    doh_fallback: bool = True

    # Server
    server_host: str = "0.0.0.0"
    server_port: int = 5000

    # Database
    database_path: str = "./data/questions.db"

    # Authentication (empty = no auth required)
    auth_token: str = ""

    # Debug
    debug: bool = False


settings = Settings()
