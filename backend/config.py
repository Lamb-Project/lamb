import os
import secrets
from dotenv import load_dotenv
from lamb.data_path import configured_root

# Load environment variables from .env file
load_dotenv()


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


# An explicit zero permits drafts and unpublishing only for regular Creators.
try:
    MAX_PUBLISHED_ASSISTANTS = int(os.getenv("MAX_PUBLISHED_ASSISTANTS", "5"))
except ValueError:
    MAX_PUBLISHED_ASSISTANTS = 5
if MAX_PUBLISHED_ASSISTANTS < 0:
    MAX_PUBLISHED_ASSISTANTS = 5


# Server Configuration
DEV_MODE = _env_bool("DEV_MODE", False)
LAMB_ENVIRONMENT = os.getenv("LAMB_ENVIRONMENT", "local").strip().lower()
if LAMB_ENVIRONMENT not in {"local", "production"}:
    raise ValueError("LAMB_ENVIRONMENT must be local or production")

# LAMB Host Configuration
# LAMB_WEB_HOST: External/public URL for browser-side requests (e.g., https://lamb.yourdomain.com in production)
# LAMB_BACKEND_HOST: Internal loopback URL for server-side requests (e.g., http://localhost:9099)
# PIPELINES_HOST: Legacy variable, falls back to LAMB_WEB_HOST for backward compatibility
LAMB_WEB_HOST = os.getenv('LAMB_WEB_HOST') or os.getenv('PIPELINES_HOST')
if not LAMB_WEB_HOST:
    raise ValueError(
        "LAMB_WEB_HOST or PIPELINES_HOST environment variable is required")
LAMB_BACKEND_HOST = os.getenv('LAMB_BACKEND_HOST')
if not LAMB_BACKEND_HOST:
    raise ValueError("LAMB_BACKEND_HOST environment variable is required")
LAMB_HOST = LAMB_WEB_HOST  # Legacy alias for backward compatibility

# Get the token from environment and strip any whitespace
# LAMB_BEARER_TOKEN is the new variable name, PIPELINES_BEARER_TOKEN is kept for backward compatibility
lamb_token = os.getenv('LAMB_BEARER_TOKEN') or os.getenv(
    'PIPELINES_BEARER_TOKEN')
if not lamb_token:
    raise ValueError(
        "LAMB_BEARER_TOKEN or PIPELINES_BEARER_TOKEN environment variable is required")
lamb_token = lamb_token.strip()

LAMB_BEARER_TOKEN = lamb_token
PIPELINES_BEARER_TOKEN = lamb_token  # Legacy alias for backward compatibility
PIPELINES_DIR = os.getenv("PIPELINES_DIR", "./lamb_assistants")

API_KEY = lamb_token
# Ollama Configuration

OLLAMA_BASE_URL = os.getenv(
    'OLLAMA_BASE_URL', 'http://host.docker.internal:11434')

OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'nomic-embed-text')

# OpenAI Configuration
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
OPENAI_BASE_URL = os.getenv('OPENAI_BASE_URL')
if not OPENAI_BASE_URL:
    raise ValueError("OPENAI_BASE_URL environment variable is required")
OPENAI_MODEL = os.getenv('OPENAI_MODEL')
if not OPENAI_MODEL:
    raise ValueError("OPENAI_MODEL environment variable is required")

# Frontend Runtime Configuration
LAMB_FRONTEND_BASE_URL = os.getenv('LAMB_FRONTEND_BASE_URL', '/creator')
LAMB_FRONTEND_LAMB_SERVER = os.getenv(
    'LAMB_FRONTEND_LAMB_SERVER') or LAMB_WEB_HOST or 'http://localhost:9099'
LAMB_ENABLE_DEBUG = _env_bool('LAMB_ENABLE_DEBUG', False)
# End users (accounts of type end_user) sign in with a password and chat outside any LMS. Off by
# default: LAMB admits LTI users, LTI creators and the administrator (access design of 13 December
# 2026, decision 32). An administrator may switch it on at their own risk.
LAMB_ALLOW_END_USER_PASSWORD_SIGNIN = _env_bool('LAMB_ALLOW_END_USER_PASSWORD_SIGNIN', False)
# Feature flag for the Library Manager microservice.
# Disabled by default since 0.9 (no 0.7+ feature uses it; production runs it off);
# set LAMB_LIBRARY_SERVER_ENABLE=ENABLE to turn on.
LAMB_ENABLE_LIBRARIES = os.getenv(
    "LAMB_LIBRARY_SERVER_ENABLE", "DISABLE").upper().strip() != "DISABLE"

# Database Configuration
LAMB_DB_PATH = str(configured_root())
LAMB_DB_PREFIX = os.getenv('LAMB_DB_PREFIX', 'LAMB_')

# Logging Configuration
GLOBAL_LOG_LEVEL = os.getenv('GLOBAL_LOG_LEVEL', 'WARNING')

# Individual module log levels (overrides GLOBAL_LOG_LEVEL if set)
MAIN_LOG_LEVEL = os.getenv('MAIN_LOG_LEVEL', GLOBAL_LOG_LEVEL)
API_LOG_LEVEL = os.getenv('API_LOG_LEVEL', GLOBAL_LOG_LEVEL)
DB_LOG_LEVEL = os.getenv('DB_LOG_LEVEL', GLOBAL_LOG_LEVEL)
RAG_LOG_LEVEL = os.getenv('RAG_LOG_LEVEL', GLOBAL_LOG_LEVEL)
EVALUATOR_LOG_LEVEL = os.getenv('EVALUATOR_LOG_LEVEL', GLOBAL_LOG_LEVEL)


# Signup Configuration
SIGNUP_ENABLED = os.getenv('SIGNUP_ENABLED', 'false').lower() == 'true'
SIGNUP_SECRET_KEY = os.getenv('SIGNUP_SECRET_KEY')
if not SIGNUP_SECRET_KEY:
    raise ValueError("SIGNUP_SECRET_KEY environment variable is required")

# LAMB signs its own sessions independently of OpenWebUI.
LAMB_JWT_SECRET = os.getenv("LAMB_JWT_SECRET", "")
if LAMB_ENVIRONMENT == "production":
    if (
        len(LAMB_JWT_SECRET) < 32
        or len(set(LAMB_JWT_SECRET)) < 12
        or any(char.isspace() for char in LAMB_JWT_SECRET)
        or LAMB_JWT_SECRET.lower().startswith(("change", "replace", "example", "your-"))
    ):
        raise ValueError(
            "Production requires a strong LAMB_JWT_SECRET. Generate one with openssl rand -hex 32."
        )
    for name in ("WEBUI_SECRET_KEY", "WEBUI_JWT_SECRET_KEY", "LAMB_KB_SERVER_TOKEN",
                 "LAMB_API_KEY", "LAMB_LIBRARY_TOKEN", "SIGNUP_SECRET_KEY", "LTI_SECRET",
                 "LTI_GLOBAL_SECRET"):
        if LAMB_JWT_SECRET == os.getenv(name):
            raise ValueError(f"LAMB_JWT_SECRET must differ from {name}")
    if LAMB_JWT_SECRET == LAMB_BEARER_TOKEN:
        raise ValueError("LAMB_JWT_SECRET must differ from LAMB_BEARER_TOKEN")
    if LAMB_BEARER_TOKEN == os.getenv("LAMB_KB_SERVER_TOKEN"):
        raise ValueError("LAMB_BEARER_TOKEN must differ from LAMB_KB_SERVER_TOKEN")
    # A value published with LAMB, as an example or as a default, opens nothing in production.
    from lamb.lti_security import PUBLIC_EXAMPLE_SECRETS
    for name, value in (
        ("LAMB_BEARER_TOKEN", LAMB_BEARER_TOKEN),
        ("SIGNUP_SECRET_KEY", SIGNUP_SECRET_KEY),
        ("LTI_SECRET", os.getenv("LTI_SECRET")),
        ("LTI_GLOBAL_SECRET", os.getenv("LTI_GLOBAL_SECRET")),
        ("LAMB_KB_SERVER_TOKEN", os.getenv("LAMB_KB_SERVER_TOKEN")),
        ("LAMB_LIBRARY_TOKEN", os.getenv("LAMB_LIBRARY_TOKEN")),
    ):
        if value and value.strip().lower() in PUBLIC_EXAMPLE_SECRETS:
            raise ValueError(
                f"{name} is an example value published with LAMB. Generate one with openssl rand -hex 32."
            )
elif not LAMB_JWT_SECRET.strip() or LAMB_JWT_SECRET == "t0p-s3cr3t":
    LAMB_JWT_SECRET = secrets.token_hex(32)

# Native administrator bootstrap
LAMB_ADMIN_NAME = os.getenv('LAMB_ADMIN_NAME')
if not LAMB_ADMIN_NAME:
    raise ValueError("LAMB_ADMIN_NAME environment variable is required")
LAMB_ADMIN_EMAIL = os.getenv('LAMB_ADMIN_EMAIL')
if not LAMB_ADMIN_EMAIL:
    raise ValueError("LAMB_ADMIN_EMAIL environment variable is required")
LAMB_ADMIN_PASSWORD = os.getenv('LAMB_ADMIN_PASSWORD')
if not LAMB_ADMIN_PASSWORD:
    raise ValueError("LAMB_ADMIN_PASSWORD environment variable is required")
# The start-up refusal of published secrets covered tokens and keys and stopped short of the
# administrator's password, which the setup script and the installation guide print as a default
# (review of 13 December 2026).
PUBLISHED_ADMIN_PASSWORDS = {"admin", "lamb", "password", "changeme", "change-me", "secret",
                             "admin123", "administrator", "0p3n-w3bu!"}
if LAMB_ENVIRONMENT == "production":
    from lamb.lti_security import PUBLIC_EXAMPLE_SECRETS as _published
    _candidate = LAMB_ADMIN_PASSWORD.strip().lower()
    if (len(LAMB_ADMIN_PASSWORD) < 12 or _candidate in PUBLISHED_ADMIN_PASSWORDS or _candidate in _published
            or _candidate == (LAMB_ADMIN_EMAIL or "").strip().lower()):
        raise ValueError(
            "Production requires a LAMB_ADMIN_PASSWORD of 12 characters or more that is not a published "
            "default. Generate one with openssl rand -base64 18."
        )

# Google Gemini Image Generation Configuration
# GEMINI_MODELS: Comma-separated list of available Gemini image generation models
# GEMINI_DEFAULT_MODEL: Default model to use when assistant specifies an invalid model
GEMINI_DEFAULT_MODEL = os.getenv(
    'GEMINI_DEFAULT_MODEL', 'gemini-2.5-flash-image-preview')
GEMINI_MODELS = os.getenv(
    'GEMINI_MODELS', 'gemini-2.5-flash-image-preview,gemini-3-pro-image-preview')

# LLM Client Pool Configuration
# Controls shared HTTP client pools for OpenAI and Ollama connectors
LLM_REQUEST_TIMEOUT = int(os.getenv('LLM_REQUEST_TIMEOUT', '120'))
LLM_CONNECT_TIMEOUT = int(os.getenv('LLM_CONNECT_TIMEOUT', '10'))
LLM_MAX_CONNECTIONS = int(os.getenv('LLM_MAX_CONNECTIONS', '50'))
OLLAMA_REQUEST_TIMEOUT = int(os.getenv('OLLAMA_REQUEST_TIMEOUT', '120'))
