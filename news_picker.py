"""
news_picker.py
News mode ke liye FRESH breaking topics chunta hai.

Purana flow: Google News RSS -> Gemini ko list di -> kabhi-kabhi "India history"
jaisa evergreen fallback. Naya flow:
  1. Google News se Hindi + English headlines (pubDate ke saath)
  2. Sirf taaza headlines rakho (default: pichle 8 ghante)
  3. Heuristic score: taazgi + breaking/emotion keywords + numbers
  4. Gemini ko sirf top candidates do, aur engaging Hindi hook maangho
  5. Gemini fail ho to fallback = sabse upar wali taaza headline (evergreen nahi)
"""

import json
import re
import warnings
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup

warnings.filterwarnings("ignore")

from gemini_client import generate

NEWS_FEEDS = [
    "https://news.google.com/rss?hl=hi&gl=IN&ceid=IN:hi",
    "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en",
]

MAX_AGE_HOURS = 8
MAX_CANDIDATES = 25

# Engagement wale shabd (Hindi + English). Heuristic score ke liye.
BREAKING_WORDS = [
    "breaking", "ब्रेकिंग", "फ्लैश", "live", "लाइव",
    "मौत", "हादसा", "धमाका", "ब्लास्ट", "आग", "अग्निकांड", "भूकंप", "बाढ़",
    "गिरफ्तार", "FIR", "एनकाउंटर", "फरार",
    "बड़ा फैसला", "बड़ा ऐलान", "ऐलान", "फैसला", "सुप्रीम कोर्ट", "हाईकोर्ट",
    "सनसनी", "बवाल", "हंगामा", "विवाद", "धोखा", "खुलासा", "सस्पेंड", "इस्तीफा",
    "रिकॉर्ड", "जीत", "हार", "टक्कर", "वायरल", "बड़ी खबर",
    "crash", "explosion", "arrested", "record", "shock", "ban", "resign",
    "crisis", "viral", "exclusive", "urgent", "alert",
]

# Ye topics Gemini ko pick nahi karne: nafrat, communal, defamation, bachche
BLOCKED_HINTS = [
    "बलात्कार", "रेप", "नाबालिग", "आत्महत्या", "suicide", "rape",
    "दंगा", "communal", "नफरत", "आतंकी हमला",
]


def _clean_title(title, source):
    """Google News title ke end mein ' - Source Name' hota hai, use hatao."""
    title = (title or "").strip()
    if source and title.endswith(f" - {source}"):
        title = title[: -len(f" - {source}")]
    return title.strip()


def _parse_pubdate(text):
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def fetch_fresh_headlines(max_age_hours=MAX_AGE_HOURS):
    """Google News feeds se taaza headlines laao (dedupe ke saath)."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    seen = set()
    items = []

    for feed in NEWS_FEEDS:
        try:
            resp = requests.get(feed, headers=headers, timeout=10)
            soup = BeautifulSoup(resp.content, features="xml")
        except Exception as e:
            print(f"⚠️ News feed error ({feed[:45]}...): {e}")
            continue

        for item in soup.find_all("item"):
            raw_title = item.find("title")
            if not raw_title:
                continue
            source_tag = item.find("source")
            source = source_tag.get_text().strip() if source_tag else ""
            title = _clean_title(raw_title.get_text(), source)
            if len(title) < 10:
                continue

            pub_tag = item.find("pubDate")
            published = _parse_pubdate(pub_tag.get_text()) if pub_tag else None
            if published is None:
                continue  # date nahi to taazgi pakki nahi, khabar skip
            if published < cutoff:
                continue

            key = re.sub(r"\W+", "", title.lower())[:40]
            if key in seen:
                continue
            seen.add(key)

            age_hours = max(0.0, (now - published).total_seconds() / 3600)
            items.append({
                "title": title,
                "source": source,
                "age_hours": round(age_hours, 1),
            })

    print(f"✅ Taaza headlines (last {max_age_hours}h): {len(items)}")
    return items


def score_headline(item):
    """Engagement score: taazgi + breaking words + numbers."""
    text = item["title"]
    low = text.lower()

    # Taazgi: 0h = 12 points, 8h = 4 points
    score = max(0.0, 12 - item["age_hours"] * 1.0)

    hits = sum(1 for w in BREAKING_WORDS if w.lower() in low)
    score += min(hits, 3) * 3

    if re.search(r"\d", text):  # numbers = concrete, shareable
        score += 2

    if any(w.lower() in low for w in BLOCKED_HINTS):
        score -= 100  # ye skip hoga

    return round(score, 2)


def rank_headlines(items):
    for it in items:
        it["heuristic_score"] = score_headline(it)
    ranked = sorted(items, key=lambda x: x["heuristic_score"], reverse=True)
    return [it for it in ranked if it["heuristic_score"] > 0][:MAX_CANDIDATES]


def _build_prompt(candidates):
    lines = []
    for i, it in enumerate(candidates, 1):
        lines.append(
            f"{i}. {it['title']} | source: {it['source'] or 'unknown'} | "
            f"{it['age_hours']}h pehle"
        )
    listing = "\n".join(lines)

    return f"""
Tu ek Hindi YouTube Shorts news editor hai (channel: TezTak). Goal: maximum engagement,
lekin khabar sach aur jimmedar honi chahiye.

Neeche aaj ki TAAZA headlines hain (sabse nayi aur sabse viral-potential pehle ho sakti hain):
{listing}

Kaam:
1. In mein se TOP 3 chuno jo abhi sabse zyada log dekhna chahenge.
   Priority: breaking/abhi-abhi ghatna, bada faisla, hadsa, khulasa, record, sanasni,
   aur wo khabar jo common aadmi se seedha judi ho.
2. Dhyan rakho: nafrat, communal bhadkao, bachchon se judi sensitive ghatna, ya
   bina pakki jankari wali afwah NA chuno.
3. Har pick ke liye:
   - "short_title": Hindi mein 60 characters se kam ka dhamakedar hook, 1-2 emoji, ek-do hashtag.
     Sirf headline ka sach dikhao, kuch bhi invent mat karo.
   - "original_topic": wahi headline jo list mein hai (copy karo).
   - "category": news / politics / sports / finance / crime / weather mein se ek.
   - "is_breaking": true/false
   - "viral_reason": ek line mein kyun chalegi.
   - "viral_score": 1 se 10.

SIRF JSON mein jawab do:
{{
  "viral_topics": [
    {{
      "original_topic": "...",
      "short_title": "...",
      "category": "news",
      "is_breaking": true,
      "viral_reason": "...",
      "viral_score": 9
    }}
  ]
}}
"""


def _parse_json(text):
    text = (text or "").strip()
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0].strip()
    return json.loads(text)


def pick_fresh_news_topics(top_n=3):
    """News mode ka main function: taaza, engaging topics return karta hai."""
    print("\n📰 Taaza breaking news dhundh raha hoon...\n")

    headlines = fetch_fresh_headlines()
    if not headlines:
        print("❌ Koi taaza headline nahi mili")
        return []

    candidates = rank_headlines(headlines)
    if not candidates:
        print("❌ Koi engaging headline nahi mili")
        return []

    topics = []
    try:
        data = _parse_json(generate(_build_prompt(candidates)))
        for t in data.get("viral_topics", []):
            t.setdefault("category", "news")
            t.setdefault("viral_score", 7)
            t.setdefault("short_title", t.get("original_topic", "Taaza khabar"))
            topics.append(t)
        topics.sort(key=lambda x: (bool(x.get("is_breaking")), x.get("viral_score", 0)), reverse=True)
        print(f"✅ Gemini ne {len(topics)} taaza topics chune")
    except Exception as e:
        print(f"⚠️ Gemini selection fail: {e}")

    # Fallback: evergreen nahi, sabse upar wali taaza headline
    if not topics:
        top = candidates[0]
        print("⚠️ Fallback: sabse engaging taaza headline use kar raha hoon")
        topics = [{
            "original_topic": top["title"],
            "short_title": top["title"][:60],
            "category": "news",
            "is_breaking": False,
            "viral_reason": "Taaza headline (heuristic pick)",
            "viral_score": 6,
        }]

    for i, t in enumerate(topics[:top_n], 1):
        print(f"  {i}. {t['short_title']} (score {t.get('viral_score')}, breaking={t.get('is_breaking')})")

    with open("logs/todays_topics.json", "w", encoding="utf-8") as f:
        json.dump(topics[:top_n], f, ensure_ascii=False, indent=2)

    return topics[:top_n]


if __name__ == "__main__":
    pick_fresh_news_topics()
