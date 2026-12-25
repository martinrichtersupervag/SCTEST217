import os

SERVER_NAME = os.environ.get("SERVER_NAME", "192.168.0.250")
SECRET_KEY = os.environ.get("SECRET_KEY", "icaros_kadi_secret_key_2026")
SECURITY_PASSWORD_SALT = os.environ.get("SECURITY_PASSWORD_SALT", "icaros_kadi_salt_2026")

# Database (PostgreSQL)
SQLALCHEMY_DATABASE_URI = os.environ.get(
    "SQLALCHEMY_DATABASE_URI",
    "postgresql://kadi:IcarosKadiSecure2026@db:5432/kadi",
)

# Uploads & Storage paths
MISC_UPLOADS_PATH = "/opt/kadi/storage/uploads"
STORAGE_PATH = "/opt/kadi/storage/data"
MAX_CONTENT_LENGTH = 20 * 1024 * 1024 * 1024  # 20 GB
CHUNK_SIZE = 10 * 1024 * 1024  # 10 MB

# Redis / Celery / Rate limiting
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
RATELIMIT_STORAGE_URI = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://redis:6379/1")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://redis:6379/2")

# Elasticsearch / OpenSearch
ELASTICSEARCH_HOSTS = [os.environ.get("ELASTICSEARCH_HOST", "http://search:9200")]
ELASTICSEARCH_ENABLE_FALLBACK = True

# Web / Static assets / Cookies (HTTP + HTTPS behind reverse proxy)
USE_X_SENDFILE = False
SESSION_COOKIE_SECURE = False
LOCALE_COOKIE_SECURE = False
PROXY_FIX_HEADERS = {"x_for": 1, "x_proto": 1, "x_host": 1}

# Authentication
AUTH_PROVIDERS = [
    {
        "type": "local",
        "allow_registration": True,
    },
]
