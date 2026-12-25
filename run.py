"""Start the app. For production use gunicorn with one worker and several threads:
    gunicorn -w 1 -k gthread --threads 12 -b 127.0.0.1:8000 run:app"""
import os
from pathlib import Path

from dotenv import load_dotenv

from ure.web import create_app
from ure.config import Settings

load_dotenv(Path(__file__).with_name(".env"), override=False)
host = os.environ.get("URE_HOST", "127.0.0.1")
settings = Settings()
# Only exempt a directly launched, loopback-only development server.
# A reverse proxy may also connect from loopback, so never infer this from a request.
if (__name__ == "__main__" and host in {"127.0.0.1", "::1", "localhost"}
        and not settings.trust_proxy and not os.getenv("URE_RATE_RUNS")):
    settings.rate_runs = 0
app = create_app(settings)

if __name__ == "__main__":
    app.run(host=host, port=int(os.environ.get("PORT", "8000")), threaded=True)
