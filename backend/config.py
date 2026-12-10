import os
import secrets
from dotenv import load_dotenv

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

# Openwebui Authentication
OWI_PATH = os.getenv('OWI_PATH')
# OWI_BASE_URL: Internal URL for backend-to-OpenWebUI API calls
OWI_TRUSTED_EMAIL_HEADER = os.getenv("WEBUI_AUTH_TRUSTED_EMAIL_HEADER") or "X-User-Email"
OWI_TRUSTED_NAME_HEADER = os.getenv("WEBUI_AUTH_TRUSTED_NAME_HEADER") or "X-User-Name"
OWI_BASE_URL = os.getenv('OWI_BASE_URL')
if not OWI_BASE_URL:
    raise ValueError("OWI_BASE_URL environment variable is required")
# OWI_PUBLIC_BASE_URL: Public URL for browser-facing redirects and login URLs
# Falls back to OWI_BASE_URL if not explicitly set
OWI_PUBLIC_BASE_URL = os.getenv('OWI_PUBLIC_BASE_URL') or OWI_BASE_URL
# Seconds LAMB waits for Open WebUI to answer one of LAMB's own service calls
# (sign-in tokens, token checks). Open WebUI calls LAMB back on every chat turn;
# a call without a limit, made while Open WebUI waits for LAMB, never returns.
OWI_HTTP_TIMEOUT_SECONDS = _env_float('OWI_HTTP_TIMEOUT_SECONDS', 10.0)
CHROMA_PATH = os.path.join(OWI_PATH, "vector_db")

# Frontend Runtime Configuration
LAMB_FRONTEND_BASE_URL = os.getenv('LAMB_FRONTEND_BASE_URL', '/creator')
LAMB_FRONTEND_LAMB_SERVER = os.getenv(
    'LAMB_FRONTEND_LAMB_SERVER') or LAMB_WEB_HOST or 'http://localhost:9099'
LAMB_FRONTEND_OPENWEBUI_SERVER = (
    os.getenv(
        'LAMB_FRONTEND_OPENWEBUI_SERVER') or OWI_PUBLIC_BASE_URL or 'http://localhost:8080'
)
LAMB_ENABLE_OPENWEBUI = _env_bool('LAMB_ENABLE_OPENWEBUI', True)
LAMB_ENABLE_DEBUG = _env_bool('LAMB_ENABLE_DEBUG', False)
# Feature flag for the Library Manager microservice.
# Disabled by default since 0.9 (no 0.7+ feature uses it; production runs it off);
# set LAMB_LIBRARY_SERVER_ENABLE=ENABLE to turn on.
LAMB_ENABLE_LIBRARIES = os.getenv(
    "LAMB_LIBRARY_SERVER_ENABLE", "DISABLE").upper().strip() != "DISABLE"

# Database Configuration
LAMB_DB_PATH = os.getenv('LAMB_DB_PATH', '/data/lamb')
LAMB_DB_PREFIX = os.getenv('LAMB_DB_PREFIX', 'LAMB_')

# Logging Configuration
GLOBAL_LOG_LEVEL = os.getenv('GLOBAL_LOG_LEVEL', 'WARNING')

# Individual module log levels (overrides GLOBAL_LOG_LEVEL if set)
MAIN_LOG_LEVEL = os.getenv('MAIN_LOG_LEVEL', GLOBAL_LOG_LEVEL)
API_LOG_LEVEL = os.getenv('API_LOG_LEVEL', GLOBAL_LOG_LEVEL)
DB_LOG_LEVEL = os.getenv('DB_LOG_LEVEL', GLOBAL_LOG_LEVEL)
RAG_LOG_LEVEL = os.getenv('RAG_LOG_LEVEL', GLOBAL_LOG_LEVEL)
EVALUATOR_LOG_LEVEL = os.getenv('EVALUATOR_LOG_LEVEL', GLOBAL_LOG_LEVEL)
OWI_LOG_LEVEL = os.getenv('OWI_LOG_LEVEL', GLOBAL_LOG_LEVEL)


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
                 "LAMB_API_KEY", "LAMB_LIBRARY_TOKEN", "SIGNUP_SECRET_KEY"):
        if LAMB_JWT_SECRET == os.getenv(name):
            raise ValueError(f"LAMB_JWT_SECRET must differ from {name}")
    if LAMB_JWT_SECRET == LAMB_BEARER_TOKEN:
        raise ValueError("LAMB_JWT_SECRET must differ from LAMB_BEARER_TOKEN")
    if LAMB_BEARER_TOKEN == os.getenv("LAMB_KB_SERVER_TOKEN"):
        raise ValueError("LAMB_BEARER_TOKEN must differ from LAMB_KB_SERVER_TOKEN")
elif not LAMB_JWT_SECRET.strip() or LAMB_JWT_SECRET == "t0p-s3cr3t":
    LAMB_JWT_SECRET = secrets.token_hex(32)

# OWI Admin Configuration
OWI_ADMIN_NAME = os.getenv('OWI_ADMIN_NAME')
if not OWI_ADMIN_NAME:
    raise ValueError("OWI_ADMIN_NAME environment variable is required")
OWI_ADMIN_EMAIL = os.getenv('OWI_ADMIN_EMAIL')
if not OWI_ADMIN_EMAIL:
    raise ValueError("OWI_ADMIN_EMAIL environment variable is required")
OWI_ADMIN_PASSWORD = os.getenv('OWI_ADMIN_PASSWORD')
if not OWI_ADMIN_PASSWORD:
    raise ValueError("OWI_ADMIN_PASSWORD environment variable is required")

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

# Validate required environment variables
required_vars = ['OWI_PATH']
missing_vars = [var for var in required_vars if not os.getenv(var)]
if missing_vars:
    raise ValueError(
        f"Missing required environment variables: {', '.join(missing_vars)}")
