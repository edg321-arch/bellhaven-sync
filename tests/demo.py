"""Try the whole thing without a token: fake Bellhaven site + fake CRM + the real pipeline and review app.

    python tests/demo.py      then open http://127.0.0.1:5057
"""
import logging, os, sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update(BELLHAVEN_BASE_URL="http://127.0.0.1:5599", BELLHAVEN_CRM_TOKEN="test-token",
                  BELLHAVEN_DB=str(Path(tempfile.mkdtemp()) / "demo.db"))

from werkzeug.serving import make_server
from tests import mock_server
from bellhaven import pipeline
from bellhaven.app import app

logging.getLogger("werkzeug").setLevel(logging.ERROR)
mock = make_server("127.0.0.1", 5599, mock_server.create_app())
threading.Thread(target=mock.serve_forever, daemon=True).start()
pipeline.run()
print("\nReview app (fake data): http://127.0.0.1:5057   Ctrl+C to stop")
app.run(host="127.0.0.1", port=5057)
