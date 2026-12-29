"""Optional Gemini API vision path for reading card photos into batch JSON.

Inside Antigravity, an agent can inspect photos directly and write the batch JSON
without needing a Gemini API key. Public CLI users can supply ``GEMINI_API_KEY``
to run ``mtg scan <photo>`` directly.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
from pathlib import Path

import httpx

from mtgshelf.scan.schema import (
    ScanBatch,
    ScannedCard,
    compute_file_sha256,
    make_batch_id,
)

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_PROMPT_PATH = Path(__file__).with_name("prompt.md")
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def load_scan_prompt() -> str:
    """Load the photo-reading prompt shipped in ``scan/prompt.md``."""
    return _PROMPT_PATH.read_text(encoding="utf-8").strip()


def _guess_mime_type(photo_path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(photo_path))
    return mime or "image/jpeg"


def parse_gemini_cards_json(raw_text: str) -> list[ScannedCard]:
    """Parse JSON-only model output into validated ``ScannedCard`` entries."""
    cleaned = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
    payload = json.loads(cleaned)
    if isinstance(payload, dict) and "cards" in payload:
        cards_raw = payload["cards"]
    elif isinstance(payload, list):
        cards_raw = payload
    else:
        raise ValueError("Gemini scan response must be a JSON object with a 'cards' array.")

    cards: list[ScannedCard] = []
    for idx, item in enumerate(cards_raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Card entry #{idx} is not a JSON object.")
        cards.append(
            ScannedCard(
                position=str(item.get("position") or f"card-{idx}"),
                name_read=str(item.get("name_read") or "unreadable"),
                set_read=str(item.get("set_read") or "unreadable"),
                number_read=str(item.get("number_read") or "unreadable"),
                foil_guess=bool(item.get("foil_guess", False)),
                language=str(item.get("language") or "en").strip().lower() or "en",
                read_confidence=float(item.get("read_confidence", 0.0)),
                resolved_scryfall_id=None,
                match="pending",
                note=str(item.get("note") or ""),
            )
        )
    return cards


def scan_photo_with_gemini(
    photo_path: Path,
    *,
    api_key: str | None = None,
    model: str = DEFAULT_GEMINI_MODEL,
    photo_label: str | None = None,
    client: httpx.Client | None = None,
) -> ScanBatch:
    """Call the Gemini REST API to read a card photo and return a ``ScanBatch``."""
    photo_path = Path(photo_path).resolve()
    if not photo_path.exists():
        raise FileNotFoundError(f"Photo not found: {photo_path}")

    key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Set GEMINI_API_KEY or use `mtg scan --template` "
            "so your agent can inspect the photo and fill the batch JSON directly."
        )

    photo_bytes = photo_path.read_bytes()
    photo_sha = compute_file_sha256(photo_path)
    encoded_image = base64.b64encode(photo_bytes).decode("ascii")
    mime_type = _guess_mime_type(photo_path)

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    request_body = {
        "contents": [
            {
                "parts": [
                    {"text": load_scan_prompt()},
                    {"inline_data": {"mime_type": mime_type, "data": encoded_image}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    own_client = client is None
    http = client or httpx.Client(timeout=60.0)
    try:
        response = http.post(
            url,
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json=request_body,
        )
        response.raise_for_status()
        data = response.json()
    finally:
        if own_client:
            http.close()

    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Unexpected Gemini API response structure: {data}") from exc

    cards = parse_gemini_cards_json(text)
    return ScanBatch(
        batch_id=make_batch_id(photo_sha),
        photo=photo_label or photo_path.name,
        photo_sha256=photo_sha,
        cards=cards,
    )


def create_template_batch(
    photo_path: Path,
    *,
    photo_label: str | None = None,
) -> ScanBatch:
    """Create a skeleton ``ScanBatch`` keyed by ``photo_sha256`` for agent/manual reading."""
    photo_path = Path(photo_path).resolve()
    if not photo_path.exists():
        raise FileNotFoundError(f"Photo not found: {photo_path}")
    photo_sha = compute_file_sha256(photo_path)
    return ScanBatch(
        batch_id=make_batch_id(photo_sha),
        photo=photo_label or photo_path.name,
        photo_sha256=photo_sha,
        cards=[],
    )
