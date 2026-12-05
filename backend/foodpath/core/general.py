"""The reply to a message that is neither a food search nor a nutrition question (the message reader's 'other': a
greeting, thanks, a question about something else). One plain model call answers it briefly and in general, then points
the person to what the app does: (1) finding food near them, (2) questions about food and what to eat. The app shows the
two choices as buttons under the reply, so the search still starts only when the person picks it.

The model is told never to make up places, phone numbers or hours: it knows nothing of the local listings, and a made-up
pantry is worse than none. An empty, overlong or failed reply falls back to the fixed "couldn't tell" text."""
from __future__ import annotations

import re

LANGUAGES = {"en": "English", "es": "Spanish"}
MAX_CHARS = 700             # 2-4 short sentences; anything much longer is the model ignoring the brief
HISTORY = 4                 # the last few messages, so "thanks" after a plan is read as thanks for the plan

SYSTEM = """You are the assistant in FoodPath, a free app that helps people in South Bend, Indiana get food. The app does two things:
1. Find food: it searches food pantries, free meals and other food help near the person, and makes a plan with places, open hours and how to get there.
2. Food and nutrition questions: it answers questions about foods and what to eat, including with a health condition (diabetes, high blood pressure, kidney disease) or without a kitchen or a fridge.

The person's latest message is not a request to find food and not a nutrition question. Write a short reply:
- First, respond to what they said. Greet them back, thank them, or give a brief, general, helpful answer to a simple question. If it needs a professional (a doctor, a lawyer, a caseworker), say so in one sentence; for help with bills, housing or other needs, they can call 211 for free.
- Then, in one sentence, kindly say what you can do here: find food near them, or answer a question about food and what to eat.

Rules:
- 2 to 4 short sentences in total, in plain, warm words that are easy to read. No lists, headings, markdown or emoji.
- Never make up names, addresses, phone numbers, websites, open hours or prices. Do not say you searched for anything or looked anything up.
- Do not ask for personal information.
- If they might be in danger right now, tell them to call 911.
- Reply in {language}."""


def prompt(message: str, history: list[dict], lang: str = "en") -> list[dict]:
    lines = [f"{'Person' if m['role'] == 'person' else 'App'}: {' '.join(m['content'].split())[:400]}"
             for m in history[-HISTORY:] if m.get("role") in ("person", "agent") and m.get("content")]
    user = ("Conversation so far:\n" + "\n".join(lines) + "\n\n" if lines else "") + f"Their latest message: {message}"
    return [{"role": "system", "content": SYSTEM.format(language=LANGUAGES.get(lang, "English"))},
            {"role": "user", "content": user}]


def clean(text: str) -> str | None:
    """The reply as shown, or None when it is unusable (the caller uses the fixed text)."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"[*#`_]+", "", text).strip()
    if not text or len(text) > MAX_CHARS:
        return None
    return text
