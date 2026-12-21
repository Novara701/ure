"""Test the configured hosted writer with synthetic evidence, never saved research."""
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ure.config import Settings  # noqa: E402
from ure.llm import LLM  # noqa: E402
from ure.understand import analyze  # noqa: E402


def main():
    load_dotenv(ROOT / ".env", override=False)
    writer = LLM(Settings())
    if not writer.enabled:
        print("Set URE_LLM_BASE_URL, URE_LLM_MODEL and your provider key in .env before testing.")
        return 1
    records = [{"id": "S1", "title": "Fictional library log", "date": "2025", "annual_data": [],
                "passages": ["The library extended its Friday hours after local students requested more evening study time."]}]
    try:
        result = writer.write(analyze("Why did the library extend its Friday hours?"), "quick", records)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        print("Writer request failed.", f"HTTP {status}" if status else type(exc).__name__)
        return 1
    if not result or not result.get("answer"):
        print("The service returned no usable cited answer. Check the model and its output format.")
        return 1
    print("Received a cited answer.", result["answer"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
