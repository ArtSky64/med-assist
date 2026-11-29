import os

os.environ.setdefault("JWT_SECRET", "test-only-secret-at-least-32-bytes-long")
os.environ.setdefault("CORS_ORIGINS", '["http://localhost:5173","http://127.0.0.1:5173"]')
