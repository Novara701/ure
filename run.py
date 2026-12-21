"""Start the app. For production use gunicorn with one worker and several threads:
    gunicorn -w 1 -k gthread --threads 12 -b 127.0.0.1:8000 run:app"""
import os
from pathlib import Path

from dotenv import load_dotenv

from ure.web import create_app

load_dotenv(Path(__file__).with_name(".env"), override=False)
app = create_app()

if __name__ == "__main__":
    app.run(host=os.environ.get("URE_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")), threaded=True)
