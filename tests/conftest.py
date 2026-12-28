"""Environment must be set before callagent.db builds its engine at import."""

import os
import tempfile

os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mktemp(suffix='.db')}")
os.environ.setdefault("OWNER_NUMBERS", "+919700000001,+919700000002,+919700000003")
os.environ.setdefault("EXOPHONE_MAP", '{"+915066000000":"+919700000001"}')
os.environ.setdefault("STREAM_AUTH_TOKEN", "test-token")
os.environ.setdefault("DASHBOARD_USER", "admin")
os.environ.setdefault("DASHBOARD_PASSWORD", "test-pass")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-anthropic-key")
