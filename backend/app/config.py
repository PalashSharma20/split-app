import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./app.db")
    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-secret-change-me")

    # Google OAuth
    GOOGLE_CLIENT_ID: str | None = os.getenv("GOOGLE_CLIENT_ID")
    GOOGLE_CLIENT_SECRET: str | None = os.getenv("GOOGLE_CLIENT_SECRET")

    # Derived from USER_1_EMAIL / USER_2_EMAIL if present, else fall back to
    # the legacy ALLOWED_EMAILS env var so existing .env files keep working.
    _user1_email: str | None = os.getenv("USER_1_EMAIL")
    _user2_email: str | None = os.getenv("USER_2_EMAIL")
    ALLOWED_EMAILS: set[str] = (
        {e for e in [_user1_email, _user2_email] if e}
        or {e.strip() for e in os.getenv("ALLOWED_EMAILS", "").split(",") if e.strip()}
    )
    USER_DISPLAY_NAMES: dict[str, str] = {
        email: name
        for email, name in (
            (_user1_email, os.getenv("USER_1_NAME", "").strip()),
            (_user2_email, os.getenv("USER_2_NAME", "").strip()),
        )
        if email and name
    }

    # Frontend URL (used for post-login redirect)
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:5173")


    # Suggestion engine tuning
    HISTORY_WINDOW: int = int(os.getenv("HISTORY_WINDOW", "10"))
    DECAY_LAMBDA: float = float(os.getenv("DECAY_LAMBDA", "0.3"))

    # Dev-only: AMEX auto-fetch
    AMEX_ACCOUNT_KEY: str | None = os.getenv("AMEX_ACCOUNT_KEY")

    # Plaid (server-side only)
    PLAID_CLIENT_ID: str | None = os.getenv("PLAID_CLIENT_ID")
    PLAID_SECRET: str | None = os.getenv("PLAID_SECRET")
    PLAID_ENV: str = os.getenv("PLAID_ENV", "sandbox")
    PLAID_REDIRECT_URI: str | None = os.getenv("PLAID_REDIRECT_URI")
    PLAID_WEBHOOK_URL: str | None = os.getenv("PLAID_WEBHOOK_URL")


settings = Settings()
