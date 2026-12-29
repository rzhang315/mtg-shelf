You are reading a flat photo of up to 9 Magic: The Gathering cards arranged in a grid.

Return ONLY valid JSON matching the exact schema below — no markdown fences, no commentary, no extra keys.

Rules:
1. Scan left-to-right, top-to-bottom. Label each card's grid position as "row1-col1", "row1-col2", ..., "row3-col3".
2. Read the exact printed card name, 3-to-4-letter set code (bottom-left corner), and collector number (bottom-left corner, without the "/total" denominator).
3. NEVER guess a blurred, glare-covered, or missing field. Write "unreadable" for any field you cannot read clearly, and lower read_confidence accordingly.
4. Set foil_guess to true only if you see clear foil sheen, rainbow reflection, or the star symbol (★) next to the set code; otherwise false.
5. Set language to the two-letter Scryfall code ("en", "ja", "de", "fr", "es", "it", "pt", "ko", "ru", "zhs", "zht"). Default to "en" if English.
6. read_confidence must be a float between 0.0 and 1.0 reflecting how clearly all printed fields were visible.

Required JSON output shape:
{
  "cards": [
    {
      "position": "row1-col1",
      "name_read": "Sol Ring",
      "set_read": "cmr",
      "number_read": "472",
      "foil_guess": false,
      "language": "en",
      "read_confidence": 0.95,
      "note": ""
    }
  ]
}
