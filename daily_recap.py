"""
daily_recap.py
Din ki sabse badi khabron ka ek recap video (~4-5 min, long-form).

Flow:
  1. Pichle RECAP_MAX_AGE_HOURS ghante ki taaza headlines (news_picker se)
  2. Heuristic score se top candidates
  3. Gemini se top N khabrein + Hindi voice-over script + stock-image queries
  4. Sources description mein deterministic tarike se bharte hain
     (Gemini ke chune hue headlines ke naam + publisher), taaki source sach ho
  5. create_auto_video() se video banao (voice + scenes + merge)
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gemini_client import generate
from news_picker import fetch_fresh_headlines, rank_headlines, _parse_json

IST = timezone(timedelta(hours=5, minutes=30))

RECAP_MAX_AGE_HOURS = 14
RECAP_STORIES = 7
MIN_SCRIPT_WORDS = 450  # ~3 min se kam ho to recap nahi banega


def _today_ist():
    return datetime.now(IST).strftime("%d %B %Y")


def _build_prompt(stories, date_text):
    listing = "\n".join(
        f"{i}. {s['title']} | source: {s['source'] or 'unknown'} | {s['age_hours']}h pehle"
        for i, s in enumerate(stories, 1)
    )
    return f"""
Tu TezTak ke liye Hindi news recap script likhta hai. Ye ek lagbhag 4-5 minute ki video hai,
jisme aaj ({date_text}) ki {RECAP_STORIES} sabse badi khabrein hain. Log ye video poore din ki
khabar ek jagah dekhne ke liye dekhenge, isliye har khabar saaf, sahi aur dhyan kheechne wali honi chahiye.

Neeche aaj ki taaza headlines hain. SIRF inhi ko use kar, kuch bhi naya ya andaaza mat jod:
{listing}

Kaam:
1. Top {RECAP_STORIES} khabrein chuno. Priority: sabse bada asar, sabse zyada logon se judi,
   aur sabse taaza. Nafrat, communal bhadkao, bachchon se judi sensitive ghatna, ya bina pakki
   jankari wali afwah skip karo.
2. "full_script": Hindi voice-over, lagbhag 650-750 shabd. Structure:
   - Intro (10-15 second): "aaj ki {RECAP_STORIES} badi khabrein" wala hook.
   - Har khabar ke liye: ek line mein headline, 2-3 chhote sentences mein wahi baat jo headline
     mein hai, phir ek line "iska aap par asar" wala analysis. Headline se aage ki fact mat banao.
   - Har khabar ke beech saaf transition ("agli khabar").
   - Outro: 2 line mein summary, phir "comment mein batao aaj sabse badi khabar kaun si lagi" aur subscribe.
   Sentences chhote aur bolne mein aasan. Kisi source ka text ya line copy mat karo.
3. "pexels_queries": {RECAP_STORIES + 1} English stock-photo search queries (intro ke liye bhi ek).
   Generic rakho jaise "parliament building india", "stock market graph", "rain city street".
   Kisi real vyakti ka naam query mein mat daalo.
4. "title": Hindi, 60 characters se kam, hook ke saath aur date ke saath.
5. "description": Hindi, 2-3 line ka intro. Source list main code jodega, isliye yahan source mat likho.
6. "hashtags": 5 hashtags, jisme #TezTak aur #NewsRecap ho.
7. "used_headlines": jin headlines ko tumne use kiya, unke index numbers ki list (jaise [2, 5, 1]).

SIRF JSON mein jawab do:
{{
  "title": "...",
  "description": "...",
  "hashtags": ["#TezTak", "#NewsRecap"],
  "full_script": "...",
  "pexels_queries": ["...", "..."],
  "used_headlines": [1, 2, 3]
}}
"""


def _sources_block(stories, used_indices):
    lines = []
    seen = set()
    for idx in used_indices:
        if not isinstance(idx, int) or not (1 <= idx <= len(stories)):
            continue
        s = stories[idx - 1]
        key = s["title"]
        if key in seen:
            continue
        seen.add(key)
        publisher = s["source"] or "source"
        lines.append(f"• {s['title']} ({publisher})")
    if not lines:
        return ""
    return "Sources (khabar ke publisher):\n" + "\n".join(lines)


def collect_stories():
    headlines = fetch_fresh_headlines(max_age_hours=RECAP_MAX_AGE_HOURS)
    return rank_headlines(headlines)


def build_recap(stories=None):
    """Recap script banao. Ready script dict return karta hai ya None."""
    if stories is None:
        stories = collect_stories()
    if len(stories) < RECAP_STORIES:
        print(f"⚠️ Sirf {len(stories)} taaza khabrein mili, recap skip")
        return None

    date_text = _today_ist()
    try:
        data = _parse_json(generate(_build_prompt(stories, date_text)))
    except Exception as e:
        print(f"❌ Recap script nahi bana: {e}")
        return None

    script_text = (data.get("full_script") or "").strip()
    word_count = len(script_text.split())
    if word_count < MIN_SCRIPT_WORDS:
        print(f"❌ Script bahut chhota hai ({word_count} shabd), recap skip")
        return None

    description = (data.get("description") or "").strip()
    sources = _sources_block(stories, data.get("used_headlines", []))
    if sources:
        description = f"{description}\n\n{sources}".strip()

    script = {
        "title": (data.get("title") or f"आज की {RECAP_STORIES} बड़ी खबरें").strip()[:95],
        "format": "news_breakdown",
        "anchor_name": "",
        "needs_heygen": False,
        "is_short": False,
        "full_script": script_text,
        "pexels_queries": data.get("pexels_queries", [])[: RECAP_STORIES + 1],
        "description": description,
        "hashtags": data.get("hashtags", ["#TezTak", "#NewsRecap"]),
        "thumbnail_text": f"आज की {RECAP_STORIES} बड़ी खबरें",
        "topic_data": {
            "category": "news",
            "stories": [s["title"] for s in stories[:RECAP_STORIES]],
        },
    }

    Path("logs").mkdir(exist_ok=True)
    with open("logs/daily_recap_latest.json", "w", encoding="utf-8") as f:
        json.dump(script, f, ensure_ascii=False, indent=2)

    print(f"✅ Recap script ready: {script['title']} ({word_count} shabd)")
    return script


if __name__ == "__main__":
    recap = build_recap()
    print("OK" if recap else "SKIPPED")
