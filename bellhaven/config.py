"""Settings. Everything comes from environment variables or a local .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path=ROOT / ".env"):
    """Tiny .env reader so there is no extra dependency. Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

BASE_URL = os.environ.get(
    "BELLHAVEN_BASE_URL", "https://analyst-assessment-production.up.railway.app"
).rstrip("/")
API_URL = BASE_URL + "/api/v1"
CRM_TOKEN = os.environ.get("BELLHAVEN_CRM_TOKEN", "")
DB_PATH = Path(os.environ.get("BELLHAVEN_DB", ROOT / "state" / "bellhaven.db"))

# The operator we are syncing. The parent account is auto-detected by name;
# set BELLHAVEN_PARENT_ID to pin it.
PARENT_NAME = "Bellhaven Senior Living"
PARENT_ID_OVERRIDE = os.environ.get("BELLHAVEN_PARENT_ID", "")

# Optional link template to the read-only CRM browser, e.g.
# https://.../crm/accounts/{id}  (shown next to each account in the review app)
CRM_BROWSER_ACCOUNT_URL = os.environ.get("CRM_BROWSER_ACCOUNT_URL", "")

# Who is approving (recorded with each decision).
REVIEWER = os.environ.get("BELLHAVEN_REVIEWER", os.environ.get("USER", "reviewer"))
