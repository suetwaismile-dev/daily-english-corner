#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smile Words daily auto-update (Gemini free tier).

用法（在仓库根目录执行）：
  export GEMINI_API_KEY="你的 Google AI Studio API Key"
  python3 tools/auto_update.py                 # 生成北京时间「今天」的 day 文件并 build
  python3 tools/auto_update.py --date 2026-12-22
  python3 tools/auto_update.py --dry-run       # 只生成并校验，结果拷到 /tmp，不留在仓库
  python3 tools/auto_update.py --force         # 即使当天文件已存在也重新生成
  python3 tools/auto_update.py --fetch-only    # 只抓 RSS 并列出候选，不调用模型（调试用）
  python3 tools/auto_update.py --selftest      # 离线自检纯函数（不联网）
  python3 tools/auto_update.py --apply-approved   # 只把 pending_quotes.json 里 status=approved 的新片并入片库
  python3 tools/auto_update.py --propose-new      # 每周一次：让 Gemini 提议 1–2 部新片台词，逐句到来源页核对后写进待审清单
  python3 tools/auto_update.py --propose-new --force   # 不是星期六也照样提议（手动补跑用）

电影栏目（2026-12-21 起）：
  - 每天由脚本从 tools/quotes_bank.json 选 2 部电影（最久没出现的优先，从没出现过的新片最优先），
    每部选 1 句最久没用过的台词（句子很短时再加 1 句），Gemini 只负责写剧情、海报和生词，不能换片、不能改台词。
  - 新片走「待审清单」tools/pending_quotes.json：只有用户把 status 改成 "approved" 的条目，才会在下一次运行时并入片库。

依赖：pip install google-genai trafilatura（trafilatura 抓不到正文时会自动退回 RSS 摘要，可不装）
环境变量：
  GEMINI_API_KEY / GOOGLE_API_KEY   必需（https://aistudio.google.com/apikey 免费申请）
  GEMINI_MODEL                      可选，默认自动挑一个可用的 flash 模型
  TARGET_DATE                       可选，等同 --date（workflow_dispatch 用）
退出码：0 成功（或当天已存在且校验通过而跳过）；1 失败（失败时不会留下半成品 day 文件）。
"""
import argparse
import datetime
import glob
import html
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
DAYS_DIR = os.path.join(ROOT, "data", "days")
sys.path.insert(0, TOOLS)
import build as B  # noqa: E402  （复用 build.py 里的 CEFR 表、词典、SVG 校验、句子切分）

LEVELS = ["A2", "B1", "B2", "C1"]
LEVEL_ORDER = ["A1", "A2", "B1", "B2", "C1", "C2"]
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
FEED_NAMES = {
    "feeds.bbci.co.uk": "BBC News", "bbc.co.uk": "BBC News", "bbci.co.uk": "BBC News", "sciencedaily.com": "ScienceDaily",
    "phys.org": "Phys.org", "nasa.gov": "NASA", "france24.com": "France 24",
    "feeds.skynews.com": "Sky News", "skynews.com": "Sky News", "aljazeera.com": "Al Jazeera", "rss.dw.com": "DW",
    "pbs.org": "PBS NewsHour", "cbsnews.com": "CBS News", "japantimes.co.jp": "The Japan Times",
    "straitstimes.com": "The Straits Times", "abc.net.au": "ABC News (Australia)",
}
TRACKING_RE = re.compile(
    r"^(utm_.*|at_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|ref|ref_src|ref_url|cmpid|cmp|ito|"
    r"ns_.*|guccounter|guce_referrer.*|guce_referrer_sig|share|smid|partner|CMP)$", re.I)

DEFAULT_FEEDS = [
    ("science", "https://www.sciencedaily.com/rss/top/science.xml"),
    ("health", "https://www.sciencedaily.com/rss/health_medicine.xml"),
    ("science", "https://phys.org/rss-feed/"),
    ("world", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("world", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("world", "https://rss.dw.com/rdf/rss-en-world"),
    ("world", "https://www.pbs.org/newshour/feeds/rss/world"),
    ("world", "https://www.cbsnews.com/latest/rss/world"),
    ("world", "https://feeds.skynews.com/feeds/rss/world.xml"),
    ("world", "https://www.france24.com/en/rss"),
    ("world", "https://www.japantimes.co.jp/feed/"),
    ("world", "https://www.straitstimes.com/news/world/rss.xml"),
    ("world", "https://www.abc.net.au/news/feed/51120/rss.xml"),
]

# --------------------------------------------------------------------------- utils


def log(msg):
    print(f"[auto_update] {msg}", flush=True)


def today_shanghai():
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    return now.date()


def clean_url(raw):
    """Return an https URL with no query string and no fragment (build.py forbids ? and #)."""
    if not raw:
        return None
    raw = raw.strip()
    try:
        u = urllib.parse.urlsplit(raw)
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)
            if not TRACKING_RE.match(k)]
    if kept:
        return None
    path = u.path or "/"
    return "https://" + u.netloc + path


def strip_tags(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def fallback_art_svg(tag):
    """A bland but valid self-drawn SVG used when the model's art is missing/invalid."""
    label = html.escape((tag or "News").split(" ")[0][:10])
    return ("<svg class=\"art\" viewBox=\"0 0 320 110\" role=\"img\" aria-label=\"news illustration\">"
            "<rect width=\"320\" height=\"110\" fill=\"#eef2f7\"/>"
            "<circle cx=\"262\" cy=\"28\" r=\"14\" fill=\"#ffd86b\"/>"
            "<rect x=\"18\" y=\"66\" width=\"284\" height=\"10\" rx=\"5\" fill=\"#c7d2e6\"/>"
            "<rect x=\"18\" y=\"84\" width=\"180\" height=\"10\" rx=\"5\" fill=\"#dbe3f0\"/>"
            f"<text x=\"18\" y=\"46\" font-size=\"18\" font-family=\"sans-serif\" fill=\"#3b4a6b\">{label}</text>"
            "</svg>")


def fallback_poster_svg(title):
    label = html.escape((title or "Film")[:16])
    return ("<svg viewBox=\"0 0 96 132\" role=\"img\" aria-label=\"film poster\">"
            "<rect width=\"96\" height=\"132\" fill=\"#1f2747\"/>"
            "<rect x=\"10\" y=\"10\" width=\"76\" height=\"66\" rx=\"4\" fill=\"#3e4e7a\"/>"
            f"<text x=\"48\" y=\"100\" font-size=\"9\" text-anchor=\"middle\" font-family=\"sans-serif\" fill=\"#ffffff\">{label}</text>"
            "</svg>")


def looks_like_json(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i == -1 or j == -1 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


# --------------------------------------------------------------------------- feed parsing

MONTHS = {m: i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(s)
        if d:
            return d.date()
    except Exception:
        pass
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})\s+([A-Z][a-z]{2})\w*\s+(\d{4})", s)
    if m and m.group(2) in MONTHS:
        try:
            return datetime.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
        except ValueError:
            pass
    return None


def parse_feed(xml_text, feed_title):
    """Minimal RSS 2.0 / Atom parser (no feedparser dependency)."""
    import xml.etree.ElementTree as ET
    items = []
    try:
        root = ET.fromstring(xml_text.strip())
    except Exception:
        return items

    def local(tag):
        return tag.split("}")[-1].lower()

    def text_of(el, *names):
        for ch in el:
            if local(ch.tag) in names:
                if ch.text and ch.text.strip():
                    return ch.text.strip()
                # Atom <link href="..."/>
                if ch.attrib.get("href"):
                    return ch.attrib["href"].strip()
        return ""

    for node in root.iter():
        ln = local(node.tag)
        if ln not in ("item", "entry"):
            continue
        title = text_of(node, "title")
        link = text_of(node, "link")
        if not link:
            for ch in node:
                if local(ch.tag) == "link" and ch.attrib.get("href"):
                    link = ch.attrib["href"]
                    break
        if not link:
            for ch in node:
                if local(ch.tag) == "guid" and (ch.text or "").startswith("http"):
                    link = ch.text.strip()
                    break
        date_raw = text_of(node, "pubdate", "published", "updated", "dc:date", "date")
        summary = text_of(node, "description", "summary", "encoded","content")
        d = parse_date(date_raw)
        if title and link:
            items.append({"title": strip_tags(title), "link": link.strip(),
                          "date": d, "summary": strip_tags(summary)[:500],
                          "feed": feed_title})
    return items


def http_get(url, timeout=18):
    import urllib.request
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html;q=0.8, */*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if getattr(r, "status", 200) != 200:
                return None
            raw = r.read()
        return raw.decode("utf-8", errors="replace")
    except Exception as e:
        log(f"GET failed {url}: {e}")
    return None


def load_feeds():
    path = os.path.join(TOOLS, "feeds.txt")
    feeds = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[1].startswith("http"):
                feeds.append((parts[0], parts[1]))
    return feeds or DEFAULT_FEEDS


def article_text(url):
    try:
        import trafilatura
    except Exception:
        return ""
    raw = http_get(url, timeout=15)
    if not raw:
        return ""
    try:
        t = trafilatura.extract(raw, include_comments=False, include_tables=False)
    except Exception:
        return ""
    return (t or "").strip()[:1600]


def collect_candidates(today, used_urls, per_feed=6):
    """Fetch all feeds, clean links, filter by recency, balance categories, fetch article text."""
    by_cat = {"science": [], "health": [], "world": []}
    seen = set(used_urls)
    for cat, feed_url in load_feeds():
        xml = http_get(feed_url, timeout=20)
        if not xml:
            continue
        host = urllib.parse.urlsplit(feed_url).netloc.replace("www.", "")
        host = host[6:] if host.startswith("feeds.") else host
        feed_name = FEED_NAMES.get(host, host)
        items = parse_feed(xml, feed_name)
        picked = 0
        for it in items:
            url = clean_url(it["link"])
            if not url or url in seen:
                continue
            d = it.get("date")
            if d and (d > today + datetime.timedelta(days=1) or (today - d).days > 5):
                continue
            if len(it["title"]) < 18 or it["title"].upper().startswith("APOD:"):
                continue
            seen.add(url)
            it["url"] = url
            it["cat"] = cat if cat in by_cat else "world"
            it["date"] = d.isoformat() if d else ""
            by_cat[it["cat"]].append(it)
            picked += 1
            if picked >= per_feed:
                break
    # interleave: newest first, round robin over categories so science/health are not crowded out
    for k in by_cat:
        by_cat[k].sort(key=lambda x: x["date"] or "", reverse=True)
    out, i = [], 0
    order = ["world", "science", "health"]
    while len(out) < 26:
        added = False
        for k in order:
            if i < len(by_cat[k]) and len(out) < 26:
                out.append(by_cat[k][i])
                added = True
        i += 1
        if not added:
            break
    for n, it in enumerate(out, 1):
        it["cid"] = f"c{n:02d}"
        full = article_text(it["url"])
        it["text"] = full if len(full) >= 300 else it["summary"][:900]
        it["full"] = len(full) >= 300
        log(f"  candidate {it['cid']} [{it['cat']}] {it['date']} {it['title'][:70]} ({'full' if it['full'] else 'summary'})")
    return out


# --------------------------------------------------------------------------- history / bank

def load_history(today):
    used_urls, used_movies = set(), {}
    used_words = {lv: set() for lv in LEVELS}
    used_patterns = {lv: set() for lv in LEVELS}
    c7, c30 = today - datetime.timedelta(days=7), today - datetime.timedelta(days=30)
    for path in sorted(glob.glob(os.path.join(DAYS_DIR, "*.json"))):
        try:
            day = json.load(open(path, encoding="utf-8"))
            d = datetime.date.fromisoformat(day.get("date", ""))
        except Exception:
            continue
        if day.get("date") == today.isoformat():
            continue
        for n in day.get("news", []):
            used_urls.add(n.get("source", {}).get("url", ""))
        if d >= c7:
            for n in day.get("news", []):
                for lv, b in n.get("levels", {}).items():
                    for w in b.get("words", []):
                        used_words.setdefault(lv, set()).add(w.get("w", "").lower())
            for m in day.get("movies", []):
                for lv, wl in m.get("words", {}).items():
                    for w in wl:
                        used_words.setdefault(lv, set()).add(w.get("w", "").lower())
            for lv, p in day.get("pattern", {}).items():
                if p.get("name"):
                    used_patterns.setdefault(lv, set()).add(p["name"])
        if d >= c30:
            for m in day.get("movies", []):
                used_movies[m.get("title", "").lower()] = day["date"]
    return {"urls": used_urls, "movies": used_movies, "words": used_words, "patterns": used_patterns}


def load_bank():
    path = os.path.join(TOOLS, "quotes_bank.json")
    if not os.path.exists(path):
        return []
    try:
        data = json.load(open(path, encoding="utf-8"))
        return data if isinstance(data, list) else data.get("films", [])
    except Exception as e:
        log(f"quotes_bank.json 读不了: {e}")
        return []


def norm_text(s):
    """Normalise a line for comparison: straight quotes, plain dashes/ellipses, single spaces, lower case."""
    s = html.unescape(s or "")
    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2014", "-"),
                 ("\u2013", "-"), ("\u2026", "..."), ("\u00a0", " ")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip().lower()


def movie_history(today, days_dir=None):
    """When was each film / each line last shown (all archived days except today)."""
    film_last, line_last = {}, {}
    for path in sorted(glob.glob(os.path.join(days_dir or DAYS_DIR, "*.json"))):
        try:
            day = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        d = day.get("date", "")
        if not d or d >= today.isoformat():
            continue
        for m in day.get("movies", []):
            t = m.get("title", "").lower()
            film_last[t] = max(film_last.get(t, ""), d)
            for ln in m.get("lines", []):
                k = (t, norm_text(ln.get("en", "")))
                line_last[k] = max(line_last.get(k, ""), d)
    return film_last, line_last


def _lemmas(w):
    out = {w}
    if w.endswith("in"):
        out.add(w + "g")  # livin' -> living
    for suf, rep in (("ies", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("d", ""), ("ing", ""), ("ing", "e"), ("ly", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            out.add(w[:-len(suf)] + rep)
    return out


def teachable(en):
    """Can the site mark at least one word of this line? build.py only takes A2–C1 words (or words that are not
    in the lists at all, marked as estimated). Skip short function words, A1 core words, and mid-sentence proper nouns."""
    for sent in re.split(r"(?<=[.!?])\s+", en or ""):
        for k, raw in enumerate(re.findall(r"[A-Za-z]+(?:'[a-z]+)?", sent)):
            if k > 0 and raw[0].isupper():
                continue  # skip mid-sentence proper nouns like Africa
            w = raw.lower().split("'")[0]
            if len(w) < 4:
                continue  # skip short function words like in/to/of/had
            found = set().union(*[B.list_levels(x) for x in _lemmas(w)])
            if (found & set(LEVELS)) and "A1" not in found:
                return True
            if not found and len(w) >= 5:
                return True
    return False


def level_word_hints(text, target_levels=None):
    """Return {lv: [word, ...]} of tokens already in text whose CEFR-J/Octanove list includes lv."""
    wanted = list(target_levels) if target_levels else list(LEVELS)
    by_lv = {lv: [] for lv in wanted}
    seen = {lv: set() for lv in wanted}
    for sent in re.split(r"(?<=[.!?])\s+", text or ""):
        for k, raw in enumerate(re.findall(r"[A-Za-z]+(?:'[a-z]+)?", sent)):
            if k > 0 and raw[0].isupper():
                continue
            w = raw.lower().split("'")[0]
            if len(w) < 3:
                continue
            for lem in sorted(_lemmas(w), key=len):
                found = B.list_levels(lem)
                if found:
                    for lv in wanted:
                        if lv in found and lem not in seen[lv]:
                            seen[lv].add(lem)
                            by_lv[lv].append(lem)
                    break
    return {lv: ws[:18] for lv, ws in by_lv.items() if ws}


def pick_movies(bank, today, n=2, days_dir=None):
    """Choose today's films and lines. Returns [(film_dict, [line indexes])].

    Films: never shown first (approved new releases ahead of classics), then the one shown longest ago;
    ties are shuffled with the date as seed, so the order is fixed for a given day but not alphabetical.
    Lines: the line shown longest ago (never shown first); if it has fewer than 8 words and the film
    has another line, the next one is added too, so short lines still give enough words to teach."""
    film_last, line_last = movie_history(today, days_dir)
    rng = random.Random(today.isoformat())
    usable = [m for m in bank if m.get("title") and m.get("lines")]
    keyed = [(film_last.get(m["title"].lower(), ""), 0 if (m.get("release") and m["title"].lower() not in film_last) else 1,
              rng.random(), i) for i, m in enumerate(usable)]
    order = [usable[k[3]] for k in sorted(keyed)]
    picks = []
    for m in order:
        if len(picks) >= n:
            break
        t = m["title"].lower()
        idx = sorted(range(len(m["lines"])),
                     key=lambda i: (line_last.get((t, norm_text(m["lines"][i].get("en", ""))), ""), i))
        first = m["lines"][idx[0]].get("en", "")
        chosen = [idx[0]]
        if len(idx) > 1 and (len(first.split()) < 8 or not teachable(first)):
            chosen.append(idx[1])
        if not any(teachable(m["lines"][i].get("en", "")) for i in chosen):
            log(f"  跳过 {m['title']}：选到的台词全是 A1 基础词，没有能标的生词")
            continue
        picks.append((m, sorted(chosen)))
    return picks


def line_indexes_for(movie, bank_entry):
    """Find which bank lines a day-file movie is showing (used when a repair call drops line_indexes)."""
    keys = [norm_text(ln.get("en", "")) for ln in bank_entry.get("lines", [])]
    found = [keys.index(norm_text(ln.get("en", ""))) for ln in movie.get("lines", [])
             if norm_text(ln.get("en", "")) in keys]
    return found or [0]


# --------------------------------------------------------------------------- new films: pending review

PENDING_FIELDS_ONLY = ("status", "proposed_on", "note", "checked_on")


def load_pending(path=None):
    path = path or os.path.join(TOOLS, "pending_quotes.json")
    if not os.path.exists(path):
        return {"pending": []}
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, list):
        data = {"pending": data}
    data.setdefault("pending", [])
    return data


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def merge_approved(bank_path=None, pending_path=None):
    """Move entries the user marked "approved" from pending_quotes.json into quotes_bank.json.
    Nothing else is ever added to the bank automatically. Returns the number of films moved."""
    bank_path = bank_path or os.path.join(TOOLS, "quotes_bank.json")
    pending_path = pending_path or os.path.join(TOOLS, "pending_quotes.json")
    if not os.path.exists(pending_path):
        return 0
    data = load_pending(pending_path)
    bank = json.load(open(bank_path, encoding="utf-8")) if os.path.exists(bank_path) else []
    titles = {m.get("title", "").lower() for m in bank}
    keep, moved = [], 0
    for e in data["pending"]:
        if str(e.get("status", "")).strip().lower() != "approved":
            keep.append(e)
            continue
        if not e.get("title") or not e.get("lines") or e["title"].lower() in titles:
            log(f"待审条目「{e.get('title')}」没有台词或片库已有同名电影，没并入")
            keep.append(e)
            continue
        entry = {k: v for k, v in e.items() if k not in PENDING_FIELDS_ONLY}
        entry["lines"] = [{"en": ln["en"], "zh": ln.get("zh", ""), "speaker": ln.get("speaker", "")} for ln in e["lines"]]
        bank.append(entry)
        titles.add(e["title"].lower())
        moved += 1
        log(f"新片并入片库：{e['title']}（{len(entry['lines'])} 句）")
    if moved:
        save_json(bank_path, bank)
        data["pending"] = keep
        save_json(pending_path, data)
    return moved


def line_on_page(line, page_text):
    """True if the whole line appears on the page (quotes, dashes, spaces and case normalised)."""
    a, b = norm_text(line), norm_text(page_text)
    return bool(a) and a in b


def page_text(url):
    raw = http_get(url, timeout=20)
    if not raw:
        return ""
    try:
        import trafilatura
        t = trafilatura.extract(raw, include_comments=False, include_tables=True) or ""
    except Exception:
        t = ""
    return t + "\n" + strip_tags(raw)


# --------------------------------------------------------------------------- gemini

class Gemini:
    def __init__(self):
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise SystemExit("缺少环境变量 GEMINI_API_KEY（去 https://aistudio.google.com/apikey 免费申请）")
        try:
            from google import genai
            from google.genai import types
        except ImportError:
            raise SystemExit("缺少 google-genai：请先 pip install google-genai requests trafilatura")
        self.genai, self.types = genai, types
        self.client = genai.Client(api_key=key)
        env_model = os.environ.get("GEMINI_MODEL", "").strip()
        self.models = ([env_model] if env_model else []) + [
            "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
        self.model = None
        self.calls = 0
        self._busy = {}  # 每个模型遇到 503 过载的次数

    def _generate(self, model, system, prompt, temperature, search=False):
        kw = dict(system_instruction=system, temperature=temperature,
                  max_output_tokens=32768)  # 2.5+ flash 的「思考」也算输出 token，8192 容易截断成半截 JSON
        if search:
            # Google 搜索接地（grounding）不能和 JSON mime type 同时用，所以这时靠提示词要求 JSON，再用 looks_like_json 解析
            kw["tools"] = [self.types.Tool(google_search=self.types.GoogleSearch())]
        else:
            kw["response_mime_type"] = "application/json"
        cfg = self.types.GenerateContentConfig(**kw)
        return self.client.models.generate_content(model=model, contents=prompt, config=cfg)

    def ask_json(self, system, prompt, temperature=0.6, search=False):
        last = ""
        for attempt in range(12):
            model = self.model or self.models[0]
            try:
                resp = self._generate(model, system, prompt, temperature, search)
                if self.model is None:
                    self.model = model
                    log(f"使用模型: {model}")
                self.calls += 1
                data = looks_like_json(getattr(resp, "text", "") or "")
                if isinstance(data, dict):
                    time.sleep(1.5)  # 免费层 RPM 较紧，慢一点
                    return data
                fr = ""
                try:
                    fr = str(resp.candidates[0].finish_reason)
                except Exception:
                    pass
                last = f"返回内容不是合法 JSON 对象（finish_reason={fr}）"
                log(f"  {last}，重试")
            except Exception as e:
                msg = str(e)
                last = msg[:300]
                low = msg.lower()
                if ("404" in msg or "not_found" in low or "not found" in low) and len(self.models) > 1:
                    if model in self.models:
                        self.models.remove(model)
                    self.model = None
                    log(f"模型 {model} 不可用，换下一个：{self.models[0]}")
                    continue
                if ("503" in msg or "unavailable" in low or "overloaded" in low or "high demand" in low):
                    busy = self._busy.get(model, 0) + 1
                    self._busy[model] = busy
                    if busy >= 2 and len(self.models) > 1:
                        if model in self.models:
                            self.models.remove(model)
                        self.model = None
                        log(f"模型 {model} 暂时过载（503），换下一个：{self.models[0]}")
                        continue
                    log(f"模型 {model} 暂时过载（503），等 15s 重试…")
                    time.sleep(15)
                    continue
                if "429" in msg or "resource_exhausted" in low or "quota" in low or "rate" in low:
                    wait = min(45, 10 * (attempt + 1))
                    log(f"触发限流，等 {wait}s 重试…")
                    time.sleep(wait)
                    continue
                time.sleep(3 + attempt * 2)
        raise RuntimeError(f"Gemini 调用失败：{last}")


# --------------------------------------------------------------------------- prompts

SYSTEM_NEWS = """你是英語學習網站「Smile Words」的內容編輯（母語級英文寫作 + 台灣繁體中文）。
你要根據候選新聞，為 A2 / B1 / B2 / C1 四個程度改寫英文新聞、挑生詞。
只輸出一個 JSON 物件，不要 markdown 代碼塊，不要任何解釋。中文一律用繁體中文。"""

SYSTEM_ART = """你是網站的 SVG 插畫師。你要為新聞畫「自繪的簡單示意插畫」。
只輸出一個 JSON 物件，不要 markdown。禁止 <script>、<image>、href、http、https、<foreignObject>、onload、onclick。"""

SYSTEM_MOVIE = """你是英語學習網站「Smile Words」的電影欄目編輯（母語級英文 + 繁體中文）。
今天的電影和台詞已經由程式選好，你不能換電影、不能改台詞。你要為各程度挑出台詞中的生詞，寫中文一句話劇情，並畫海報 SVG。
只輸出一個 JSON 物件，不要 markdown。中文一律用繁體中文。"""

SYSTEM_PROPOSE = """你是英語學習網站「Smile Words」的新片台詞研究員。你必須用 Google 搜尋找真實來源，
只能提交在來源網頁上一字不差出現的台詞；找不到就回傳空陣列，絕不編造、改寫或憑記憶補台詞。
最後只輸出一個 JSON 物件，不要 markdown、不要其他文字。中文一律用繁體中文。"""

SYSTEM_PATTERN = """你是英語學習網站「Smile Words」的句型老師。你要從指定新聞的英文原句挑一句，拆解文法。
只輸出一個 JSON 物件，不要 markdown。中文一律用繁體中文。"""

SYSTEM_QUIZ = """你是英語學習網站「Smile Words」的出題老師。你要用當天生詞出選擇題（測「最接近的意思」）。
只輸出一個 JSON 物件，不要 markdown。中文一律用繁體中文。"""


def stage1_news(gem, today, candidates, hist):
    cands = [{"cid": c["cid"], "cat": c["cat"], "source": c["feed"], "date": c["date"],
              "title": c["title"], "text": c["text"]} for c in candidates]
    avoid_words = {lv: sorted(list(hist["words"].get(lv, [])))[:60] for lv in LEVELS}
    prompt = f"""今天是 {today.isoformat()}。以下是候選新聞（JSON 陣列）。請選出 **5 到 6 條**，並為每條寫各程度的改寫。

## 選擇規則
- 每個程度（A2、B1、B2、C1）都必須有 **3 到 5 條**新聞可看（透過在該條的 levels 裡放對應級別來分配）。
- A2 / B1 適合輕鬆、具體的新聞（科學、動物、健康、生活）；B2 / C1 適合政治、經濟、國際、外交。
- 每條新聞最多放 3 個 level，可以只放 1 個 level；同一條可以在多個 level 出現，但每級改寫要真正按該級難度重寫。
- 只能選 cid 在候選清單裡的新聞；事實只能來自該條的 text 欄位，不要編造數字、人名或引述。

## 每個 level 的寫作要求
- `title`：英文標題，簡短。
- `en`：英文改寫。長度約：A2 60–85 詞、B1 75–100 詞、B2 85–120 詞、C1 90–130 詞。句子用一般新聞英文，符合該程度。
- 在 `en` 裡，把該 level 的每個生詞用 `**word**` 標出來（一個生詞只標第一次出現即可），**加粗內容必須跟 words 裡的 w 或 forms 其中一項完全對應（不分大小寫）**，不要把兩個字一起加粗。
- `zh`：繁體中文摘要，130–230 字。
- `words`：每塊 2 到 4 個生詞，全部屬於該 level 的程度：
  - A2 選最基礎的字（如 government、village、danger）；B1 選常見但稍難的字；B2 選較書面/抽象的字；C1 選高級書面詞（如 scrutiny、undermine）或該領域的專業詞。
  - 欄位：`w`（原形小寫）、`ipa`（像 "/ˈhʌni/"）、`pos`（n./v./adj./adv./prep./conj./phr.）、`zh`（繁體中文釋義）、`en`（簡單英文釋義，≤8 詞）、`emoji`（一個）。
  - 若生詞在 `en` 裡以屈折形出現（如 blocked、starving），在 `forms` 陣列列出它的實際拼寫（小寫），並在 `en` 裡加粗那個拼寫。
  - 只有專有名詞 / 極專業、字典少見的詞才加 `"est": true`（表示不在 CEFR 詞表裡、預估等級）；一般常用字不要加。
- `tag`：給整條新聞一個短標籤，格式「中文 English」，如「日本 Japan」「科學 Science」。
- 避免使用最近 7 天已用過的詞：{json.dumps(avoid_words, ensure_ascii=False)[:1800]}

## 輸出格式（只輸出這個）
{{"news_label": "12 月 17–20 日的國際消息", "news": [{{"cid": "c03", "tag": "科學 Science", "levels": {{"A2": {{"title": "...", "en": "...", "zh": "...", "words": [{{"w": "honey", "ipa": "/ˈhʌni/", "pos": "n.", "zh": "蜂蜜", "en": "a sweet food bees make", "emoji": "🍯"}}]}}, "B1": {{...}}}}}}]}}

## 候選新聞
{json.dumps(cands, ensure_ascii=False)}"""
    return gem.ask_json(SYSTEM_NEWS, prompt, temperature=0.7)


def stage2_art(gem, news_items):
    brief = []
    for n in news_items:
        first = next(iter(n.get("levels", {}).values()), {})
        brief.append({"cid": n.get("cid") or n.get("id"), "tag": n.get("tag"),
                      "title": first.get("title", "")})
    prompt = f"""為以下每條新聞畫一張 320×110 的扁平風格自繪示意插畫。
規則：每張一個 `<svg class="art" viewBox="0 0 320 110" role="img" aria-label="簡短英文描述">…</svg>`；
只畫通用物件/場景剪影（不要真實人物臉孔、商標、logo、片名、真實建築照片感）；
最多 10 個形狀；只能用 fill / stroke / stroke-width / opacity 這類屬性；不要文字（除非少於 6 個英文字母的短字）；
禁止 script、image、href、http、https、foreignObject、onload、onclick。
輸出：{{"arts": [{{"cid": "c03", "svg": "<svg ...>...</svg>"}}]}}，每條新聞都要有一張。
新聞：{json.dumps(brief, ensure_ascii=False)}"""
    return gem.ask_json(SYSTEM_ART, prompt, temperature=0.8)


def stage3_movies(gem, today, picks):
    """picks = pick_movies(...). Gemini only writes plot_zh / poster / words for these exact lines."""
    short = []
    for m, idxs in picks:
        item = {"title": m["title"], "zh_title": m.get("zh_title", ""), "genre": m.get("genre", ""),
                "lines": [m["lines"][i] for i in idxs]}
        if m.get("release"):
            item["release"] = m["release"]
        else:
            item["year"] = m.get("year")
        short.append(item)
    prompt = f"""今天是 {today.isoformat()}。今天的電影欄目已經由程式選好下面 {len(short)} 部電影和台詞（台詞已逐字核對過）。
請為**每一部**產出網站欄位，不能增加、刪除或更換電影，也不能修改、翻譯或增刪台詞。

每部電影要輸出：
- `title`：必須與下面的 title 完全一致。
- `plot_zh`：一句話中文（繁體）劇情，≤45 字，不劇透結局。
- `poster`：一張 96×132 的手繪 SVG 海報：`<svg viewBox="0 0 96 132" role="img" aria-label="...">…</svg>`；自繪幾何/剪影，不要真實劇照、人物肖像、logo、片名（可用最多 8 個英文字母片名縮寫），不要 http/href/image/script/foreignObject/onload/onclick；最多 10 個形狀。
- `words`：只放真的出現在該片 lines 裡的生詞（原形或屈折形都可以，不分大小寫）；每部電影在 1 到 4 個 level 放詞、每 level 1 到 3 個；
  兩部電影合起來，盡量讓 A2/B1/B2/C1 四個 level 都至少有 1 部電影有生詞（台詞太短做不到就算了，不要硬湊不在台詞裡的字）。
  每個詞欄位：`w`（原形小寫）、`ipa`（"/.../"）、`pos`、`zh`（繁體）、`en`（≤8 詞簡單英文）、`emoji`；若台詞中的字形與原形不同，加 `match`（台詞中實際出現的字串，如 "consequences"）。
  難度：A2 最基礎、C1 最高級。只選對該程度有學習價值、且不是極常見（the/very/good 這類）的詞。每個 level 的詞，其 CEFR 詞表等級必須落在該 level（例如被標為 B2 詞表的字不要放進 C1）；不確定就不放。
  例：A2 可放 die / afraid；B1 可放 refuse；B2 可放 betray；C1 可放 mercy / vengeance。
- `movie_note`：可省略；若有寫一句給讀者的小註。

輸出：{{"movies": [{{"title": "Casablanca", "plot_zh": "...", "poster": "<svg ...>...</svg>", "words": {{"A2": [{{"w": "kid", "ipa": "/kɪd/", "pos": "n.", "zh": "孩子", "en": "a child", "emoji": "🧒"}}]}}}}], "movie_note": "..."}}

今天的電影：{json.dumps(short, ensure_ascii=False)}"""
    return gem.ask_json(SYSTEM_MOVIE, prompt, temperature=0.7)


def stage_propose(gem, today, bank, pending):
    """Weekly: ask Gemini (with Google Search) for 1–2 new releases with lines quoted on a real page."""
    known = sorted({m.get("title", "") for m in bank} | {e.get("title", "") for e in pending})
    lo, hi = today - datetime.timedelta(days=45), today + datetime.timedelta(days=30)
    prompt = f"""今天是 {today.isoformat()}。請用 Google 搜尋，找 1 到 2 部在 {lo.isoformat()} 到 {hi.isoformat()} 之間在美國上映（或即將上映）的英語電影，
每部找 1 到 3 句官方預告片或正片裡的英文台詞，供英語學習網站使用。

硬性規則：
1. 每句台詞都必須**一字不差**出現在你給的 `source_url` 網頁正文裡（加引號直接引用的那種）。程式會去打開這個網址逐句比對，對不上的句子會被丟掉。
2. `source_url` 必須是那篇文章本身的 https 網址（官方網站、片商新聞稿、Variety / The Hollywood Reporter / Deadline / IGN / Entertainment Weekly 等可靠媒體），不能是 YouTube、社群網站、搜尋結果頁或 Google 轉址連結，網址裡不能有 ? 或 #。
3. 不要髒話、性、血腥暴力的句子；每句 4 到 30 個英文詞為佳。
4. 不要提片庫或待審清單裡已有的電影：{json.dumps(known, ensure_ascii=False)[:3000]}
5. 找不到符合規則的電影就輸出 {{"films": []}}，不要硬湊。

每部電影的欄位（全部必填，中文用繁體）：
- `title`：英文官方片名；`zh_title`：台灣或香港通用中文片名，沒有就空字串；`genre`：如 "科幻 Sci-fi"；
- `release`：美國上映日 YYYY-MM-DD；`year`：上映年份（整數）；`meta`：「導演 英文名・主演英文名、英文名」；
- `source`：中文一句話說明來源，例如「官方預告片，引自 Variety 報導」；`source_url`：見規則 2；
- `lines`：[{{"en": "原句", "zh": "你的繁體中文翻譯", "speaker": "角色名（演員名）"}}]。

只輸出：{{"films": [{{"title": "...", "zh_title": "...", "genre": "...", "release": "2027-01-15", "year": 2027, "meta": "...", "source": "...", "source_url": "https://...", "lines": [{{"en": "...", "zh": "...", "speaker": "..."}}]}}]}}"""
    return gem.ask_json(SYSTEM_PROPOSE, prompt, temperature=0.3, search=True)


def propose_new(today, force=False):
    """Weekly step. Proposals only reach pending_quotes.json, line by line checked on their source page."""
    if not force and today.weekday() != 5:
        log("今天不是星期六，不提議新片（要手動補跑加 --force）")
        return 0
    pending_path = os.path.join(TOOLS, "pending_quotes.json")
    data = load_pending(pending_path)
    bank = load_bank()
    gem = Gemini()
    try:
        res = stage_propose(gem, today, bank, data["pending"])
    except Exception as e:
        log(f"提議新片失敗：{e}")
        return 0
    known = {m.get("title", "").lower() for m in bank} | {e.get("title", "").lower() for e in data["pending"]}
    added = 0
    for f in (res or {}).get("films", [])[:2]:
        title = str(f.get("title", "")).strip()
        url = clean_url(f.get("source_url", ""))
        if not title or title.lower() in known or not url:
            log(f"跳过「{title}」：片名重复、缺少或网址不合格（{f.get('source_url')}）")
            continue
        if re.search(r"(youtube\.com|youtu\.be|google\.|facebook\.com|instagram\.com|x\.com|twitter\.com|tiktok\.com)", url):
            log(f"跳过「{title}」：来源是影音/社群/搜索页，没法逐句核对")
            continue
        try:
            datetime.date.fromisoformat(str(f.get("release", "")))
        except ValueError:
            log(f"跳过「{title}」：release 日期格式不对")
            continue
        text = page_text(url)
        if not text.strip():
            log(f"跳过「{title}」：打不开来源页 {url}")
            continue
        ok_lines = []
        for ln in f.get("lines", []):
            en = str(ln.get("en", "")).strip()
            if en and ln.get("zh") and ln.get("speaker") and line_on_page(en, text):
                ok_lines.append({"en": en, "zh": ln["zh"], "speaker": ln["speaker"]})
            else:
                log(f"  丢掉一句（来源页上找不到原文或缺字段）：{en[:80]}")
        if not ok_lines:
            log(f"跳过「{title}」：没有一句能在来源页上逐字找到")
            continue
        entry = {"title": title, "zh_title": f.get("zh_title", ""), "genre": f.get("genre", ""),
                 "year": int(f.get("year") or str(f.get("release"))[:4]), "release": f["release"],
                 "meta": f.get("meta", ""), "source": f.get("source", ""), "source_url": url,
                 "lines": ok_lines, "status": "pending", "proposed_on": today.isoformat(),
                 "checked_on": today.isoformat(), "note": ""}
        data["pending"].append(entry)
        known.add(title.lower())
        added += 1
        log(f"加入待审清单：{title}（{len(ok_lines)} 句，已在 {url} 逐句核对）")
    save_json(pending_path, data)
    log(f"本周提议完成：新增 {added} 部待审电影。用户把 status 改成 \"approved\" 后，下一次每日运行会并入片库。")
    return added


def stage4_pattern(gem, news_items):
    texts = {}
    for lv in LEVELS:
        texts[lv] = [b.get("en", "").replace("**", "") for n in news_items
                     for l, b in n.get("levels", {}).items() if l == lv]
    prompt = f"""為每個程度挑一句今天新聞裡的完整句子，拆解句型。
規則：
- `sentence` 必須是該 level 某條新聞英文（去掉 ** 後）裡的一段**完整句子，逐字照抄，不可改標點或詞形。
- `parts`：把句子依序切成至少 2 個區塊，每個區塊是 `{{"t": "原文片段", "r": "成分名（繁體）"}}`，可選 `n`（短註）。所有 `t` 用單一空格連接起來必須**完全等於** `sentence`（注意空格與標點都要剛好）。
- `name`：句型名稱（中文或英文短句），`name_zh`（可選）、`explain`（1–3 句繁體中文解釋為什麼這樣寫）、`examples`（2 句日常情境例句，各有 en 與 zh）、`tip`（可選，常見錯誤）。
- 四個 level 用不同的文法點：A2 時態或簡單結構；B1 關係子句、條件句、比較；B2 分詞構句、by…to…、倒裝等；C1 帶插入子句的長句。
- 避免重複最近用過的句型名稱（僅參考）。

各 level 可選的句子（每條已是去 ** 後的原文，句子是其中一部分）：
{json.dumps(texts, ensure_ascii=False)}

輸出：{{"pattern": {{"A2": {{"sentence": "...", "name": "...", "name_zh": "...", "parts": [{{"t": "...", "r": "主語"}}], "explain": "...", "examples": [{{"en": "...", "zh": "..."}}], "tip": "..."}}, "B1": {{...}}, "B2": {{...}}, "C1": {{...}}}}}}"""
    return gem.ask_json(SYSTEM_PATTERN, prompt, temperature=0.4)


def stage5_quiz(gem, news_items):
    pool = {}
    for lv in LEVELS:
        ws = []
        for n in news_items:
            b = n.get("levels", {}).get(lv)
            if b:
                for w in b.get("words", []):
                    if w.get("w") and w.get("zh"):
                        ws.append({"w": w["w"], "zh": w["zh"]})
        pool[lv] = ws
    prompt = f"""為每個程度出 3 題選擇題，測當天生詞的意思。
規則：每題 `q` 是一句簡短英文例句，把考的字用 `**word**` 標出（引數的詞可以稍微變化語境，但字要一模一樣）；`opts` 給 2 到 4 個**繁體中文**選項（一個正解、其他是干擾）；`ok` 是正解在 opts 的下標（0 開始，整數）。三個 level 各出 3 題。
可用生詞池：{json.dumps(pool, ensure_ascii=False)[:4000]}
輸出：{{"quiz": {{"A2": [{{"q": "Bees make **honey** from flowers.", "opts": ["蜂蜜", "牛奶", "麵包"], "ok": 0}}], "B1": [], "B2": [], "C1": []}}}}"""
    return gem.ask_json(SYSTEM_QUIZ, prompt, temperature=0.6)


# --------------------------------------------------------------------------- assembly

def assemble_news_item(raw, cand_by_cid, art=None, old_source=None):
    """Turn a model-authored news entry (cid + tag + levels) into a full day-file news item."""
    src = old_source
    if src is None:
        c = cand_by_cid.get(raw.get("cid"))
        if not c:
            raise ValueError(f"未知 cid: {raw.get('cid')}")
        src = {"name": c["feed"], "title": c["title"], "date": c["date"], "url": c["url"]}
    item = {"id": raw.get("cid") or raw.get("id") or "story", "tag": raw.get("tag", ""),
            "art": art or raw.get("art") or fallback_art_svg(raw.get("tag", "")),
            "source": src, "levels": raw.get("levels", {})}
    for lv, b in list(item["levels"].items()):
        if lv not in LEVELS:
            item["levels"].pop(lv)
            continue
        b.setdefault("title", "")
        b.setdefault("en", "")
        b.setdefault("zh", "")
        b["words"] = [w for w in b.get("words", []) if isinstance(w, dict) and w.get("w")]
    return item


def assemble_movie(raw, bank_by_title, old=None):
    bank = bank_by_title.get(str(raw.get("title", "")).lower())
    if not bank:
        raise ValueError(f"片庫裡沒有這部電影: {raw.get('title')}")
    idxs = raw.get("line_indexes")
    lines = bank.get("lines", [])
    if isinstance(idxs, list) and idxs:
        chosen = [lines[i] for i in idxs if isinstance(i, int) and 0 <= i < len(lines)]
        if not chosen:
            chosen = lines[:1]
    else:
        chosen = lines[:1]
    genres = bank.get("genre", "")
    words = {}
    for lv, wl in (raw.get("words") or {}).items():
        if lv in LEVELS:
            words[lv] = [w for w in wl if isinstance(w, dict) and w.get("w")]
    mv = {
        "title": bank["title"],
        "zh_title": bank.get("zh_title", ""),
        "genre": genres,
        "meta": bank.get("meta", ""),
        "plot_zh": raw.get("plot_zh") or (old or {}).get("plot_zh", ""),
        "poster": raw.get("poster") or (old or {}).get("poster") or fallback_poster_svg(bank["title"]),
        "lines": [{"en": ln.get("en", ""), "zh": ln.get("zh", ""), "speaker": ln.get("speaker", "")}
                  for ln in chosen],
        "source": bank.get("source", "電影原句"),
        "words": words,
    }
    if bank.get("release"):  # 经用户批准并入的新片：按 build.py 的规则用 release 日期，不算经典老片
        mv["release"] = bank["release"]
    else:
        mv["classic"] = True
        mv["year"] = int(bank.get("year") or 0)
    if bank.get("source_url"):
        mv["source_url"] = bank["source_url"]
    if not mv["zh_title"]:
        mv.pop("zh_title")
    return mv


def assemble_day(today, st1, st2, st3, st4, st5, candidates, picks):
    cand_by_cid = {c["cid"]: c for c in candidates}
    arts = {a.get("cid"): a.get("svg") for a in (st2 or {}).get("arts", [])}
    bank = {m["title"].lower(): m for m in load_bank()}
    news = [assemble_news_item(n, cand_by_cid, arts.get(n.get("cid"))) for n in st1.get("news", [])]
    by_title = {str(m.get("title", "")).lower(): m for m in (st3 or {}).get("movies", [])}
    movies = []
    for film, idxs in picks:  # 只用程序选的电影和台词；模型漏掉的片也照样放上，缺的栏位交给修复轮补
        raw = dict(by_title.get(film["title"].lower()) or {"title": film["title"]})
        raw["title"], raw["line_indexes"] = film["title"], idxs
        movies.append(assemble_movie(raw, bank))
    day = {
        "date": today.isoformat(),
        "news_label": st1.get("news_label", ""),
        "news": news,
        "movies": movies,
        "pattern": (st4 or {}).get("pattern", {}),
        "quiz": (st5 or {}).get("quiz", {}),
    }
    if st3.get("movie_note"):
        day["movie_note"] = st3["movie_note"]
    return day


# --------------------------------------------------------------------------- validation & fixes

def run_build_check():
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "build.py"), "--check"],
                       cwd=ROOT, capture_output=True, text=True)
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    errs = [ln.strip()[2:].strip() for ln in out.splitlines() if ln.strip().startswith("- ")]
    return p.returncode == 0, errs, out


def strip_bold(block, wd):
    forms = [wd.get("w", "")] + list(wd.get("forms") or [])
    en = block.get("en", "")
    for f in forms:
        if not f:
            continue
        en = re.sub(r"\*\*(" + re.escape(f) + r")\*\*", r"\1", en, flags=re.I)
    block["en"] = en


def fix_word_list(words, lv, notes, where):
    keep = []
    for wd in words:
        if not isinstance(wd, dict) or not wd.get("w"):
            continue
        head = wd.get("head") or wd["w"]
        found = B.list_levels(head)
        if found and lv not in found:
            notes.append(f"{where}: drop '{wd['w']}'（詞表等級 {'/'.join(sorted(found, key=LEVEL_ORDER.index))}，不是 {lv}）")
            continue
        if found:
            wd.pop("est", None)
        elif not wd.get("est"):
            wd["est"] = True
        hit = B.lookup(wd["w"])
        if not re.fullmatch(r"/[^/]+/", wd.get("ipa") or ""):
            if hit and hit[1]:
                wd["ipa"] = "/" + hit[1].strip("/") + "/"
            elif wd.get("ipa"):
                wd["ipa"] = "/" + str(wd["ipa"]).strip("/") + "/"
            else:
                wd["ipa"] = "/" + wd["w"] + "/"
        if not wd.get("zh") and hit:
            wd["zh"] = hit[2]
        if not wd.get("pos"):
            wd["pos"] = "n."
        if not wd.get("en"):
            wd["en"] = wd.get("zh", "")
        keep.append(wd)
    return keep


def autofix(day):
    """Deterministic fixes that never change meaning (CEFR level, est flag, ipa, invalid SVG)."""
    notes = []
    for item in day.get("news", []):
        if not isinstance(item.get("art"), str):
            item["art"] = fallback_art_svg(item.get("tag", ""))
        tmp = []
        B.check_svg(item["art"], "art", tmp)
        if tmp:
            item["art"] = fallback_art_svg(item.get("tag", ""))
            notes.append(f"replace invalid art for tag={item.get('tag')}")
        for lv, block in list(item.get("levels", {}).items()):
            if lv not in LEVELS:
                item["levels"].pop(lv)
                continue
            before = block.get("words", [])
            block["words"] = fix_word_list(before, lv, notes, f"news {item.get('id')} {lv}")
            kept = {id(w) for w in block["words"]}
            for wd in before:
                if id(wd) not in kept and isinstance(wd, dict) and wd.get("w"):
                    strip_bold(block, wd)
    bank = {m["title"].lower(): m for m in load_bank()}
    for mv in day.get("movies", []):
        if not isinstance(mv.get("poster"), str):
            mv["poster"] = fallback_poster_svg(mv.get("title", ""))
        tmp = []
        B.check_svg(mv["poster"], "poster", tmp)
        if tmp:
            mv["poster"] = fallback_poster_svg(mv.get("title", ""))
        for lv, wl in list((mv.get("words") or {}).items()):
            if lv not in LEVELS:
                mv["words"].pop(lv)
                continue
            mv["words"][lv] = fix_word_list(wl, lv, notes, f"movie {mv.get('title')} {lv}")
        # re-attach bank lines in case repair changed title/line_indexes
        bk = bank.get(mv.get("title", "").lower())
        if bk and not mv.get("lines"):
            mv["lines"] = [dict(x) for x in bk.get("lines", [])[:1]]
    for n in notes:
        log(f"  autofix: {n}")
    return day


def classify_errors(errors, day):
    """Group build.py error strings by the fragment they belong to."""
    groups = {"news": {}, "movies": {}, "pattern": {}, "quiz": {}, "global": []}
    for e in errors:
        m = re.search(r"news\[(\d+)\]", e)
        if m:
            groups["news"].setdefault(int(m.group(1)), []).append(e)
            continue
        m = re.search(r"movie '([^']+)'", e)
        if m:
            groups["movies"].setdefault(m.group(1), []).append(e)
            continue
        m = re.search(r"pattern (A2|B1|B2|C1)", e)
        if m:
            groups["pattern"].setdefault(m.group(1), []).append(e)
            continue
        m = re.search(r"quiz (A2|B1|B2|C1)", e)
        if m:
            groups["quiz"].setdefault(m.group(1), []).append(e)
            continue
        groups["global"].append(e)
    return groups


def repair(gem, today, day, errors):
    """Send only the broken fragments (in their stage-output shape) + the error text to the model."""
    g = classify_errors(errors, day)
    parts, payload = [], {}
    if g["news"]:
        news_frag = []
        for i in sorted(g["news"]):
            if i < len(day["news"]):
                n = day["news"][i]
                news_frag.append({"index": i, "tag": n.get("tag", ""), "levels": n.get("levels", {})})
                hint_bits = []
                for lv, blk in (n.get("levels") or {}).items():
                    if lv in LEVELS and isinstance(blk, dict):
                        hs = level_word_hints(blk.get("en", ""), [lv]).get(lv)
                        if hs:
                            hint_bits.append(f"{lv}正文裡符合詞表的現成詞: {', '.join(hs)}")
                hint_str = ("｜提示：" + "；".join(hint_bits)) if hint_bits else ""
                parts.append(f"[news {i}] " + "；".join(g["news"][i]) + hint_str)
        if news_frag:
            payload["news"] = news_frag
    if g["movies"]:
        mv_frag = []
        for title, errs in g["movies"].items():
            mv = next((m for m in day["movies"] if m.get("title") == title), None)
            if not mv:
                continue
            mv_frag.append({"title": mv["title"], "lines": mv.get("lines", []), "words": mv.get("words", {}),
                            "plot_zh": mv.get("plot_zh", "")})
            all_lines = " ".join(ln.get("en", "") for ln in mv.get("lines", []))
            hs = level_word_hints(all_lines)
            hint_str = ("｜台詞符合詞表的詞：" + "；".join(f"{lv}: {', '.join(ws)}" for lv, ws in hs.items())) if hs else ""
            parts.append(f"[movie {title}] " + "；".join(errs) + hint_str)
        if mv_frag:
            payload["movies"] = mv_frag
    for lv, errs in g["pattern"].items():
        payload.setdefault("pattern", {})[lv] = day.get("pattern", {}).get(lv, {})
        parts.append(f"[pattern {lv}] " + "；".join(errs))
    for lv, errs in g["quiz"].items():
        payload.setdefault("quiz", {})[lv] = day.get("quiz", {}).get(lv, [])
        parts.append(f"[quiz {lv}] " + "；".join(errs))
    if g["global"]:
        parts.append("[全站/其他] " + "；".join(g["global"]))
    if not parts:
        return None
    prompt = f"""下面是一份「Smile Words」day 檔（{today.isoformat()}）在 build.py 校驗時出現的錯誤，以及出錯片段的目前內容。
請只修正列出的片段，規則與生成時相同：繁體中文；英文依程度；`**加粗**` 必須精確對應 words 的 w 或 forms；CEFR 等級要對；SVG 不得含 http/href/script/image/foreignObject/onload/onclick 等；句型 sentence 必須逐字等於該級新聞中的完整一句，parts 的 t 用單一空格連接要等於 sentence；每級至少 3 條新聞、每級 3 題測驗。

錯誤：
{chr(10).join(parts)}

目前出錯片段（JSON）：
{json.dumps(payload, ensure_ascii=False)[:12000]}

請輸出（只包含需要修的鍵，其餘可省略）：
{{"news": [{{"index": 0, "tag": "...", "levels": {{...}}}}], "movies": [{{"title": "...", "plot_zh": "...", "poster": "<svg ...>", "words": {{...}}}}], "pattern": {{"A2": {{...}}}}, "quiz": {{"A2": [{{...}}]}}}}
注意：news 的 levels 裡每個 level 都要是完整內容；movies 不能換片、不能改台詞，title 照抄，words 裡的詞必須真的出現在 lines 裡；pattern 的每個 level 要完整。"""
    return gem.ask_json(SYSTEM_NEWS, prompt, temperature=0.3)


def apply_repair(day, fix):
    if not isinstance(fix, dict):
        return
    cand_by_cid = {}
    for i, raw in enumerate(fix.get("news") or []):
        try:
            idx = int(raw.get("index"))
            old = day["news"][idx]
            cand_by_cid[raw.get("cid", "")] = None
            src = old.get("source")
            new_item = assemble_news_item(raw, {}, art=old.get("art"), old_source=src)
            new_item["id"] = old.get("id", new_item["id"])
            day["news"][idx] = new_item
        except Exception as e:
            log(f"  news repair skip: {e}")
    bank = {m["title"].lower(): m for m in load_bank()}
    for raw in fix.get("movies") or []:
        try:
            title = raw.get("title", "")
            for j, old in enumerate(day["movies"]):
                if old.get("title", "").lower() == title.lower():
                    merged = dict(raw)
                    bk = bank.get(old.get("title", "").lower(), {})
                    merged["title"] = old.get("title", "")  # 修复时也不许换片
                    merged["line_indexes"] = line_indexes_for(old, bk)  # 也不许换台词
                    day["movies"][j] = assemble_movie(merged, bank, old=old)
                    break
        except Exception as e:
            log(f"  movie repair skip: {e}")
    for lv, p in (fix.get("pattern") or {}).items():
        if lv in LEVELS and isinstance(p, dict):
            day.setdefault("pattern", {})[lv] = p
    for lv, q in (fix.get("quiz") or {}).items():
        if lv in LEVELS and isinstance(q, list):
            day.setdefault("quiz", {})[lv] = q


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=os.environ.get("TARGET_DATE", "") or "")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--apply-approved", action="store_true")
    ap.add_argument("--propose-new", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    today = datetime.date.fromisoformat(args.date) if args.date else today_shanghai()
    if args.apply_approved:
        n = merge_approved()
        log(f"并入 {n} 部用户批准的新片")
        return 0
    if args.propose_new:
        propose_new(today, force=args.force)
        return 0
    if not args.fetch_only:
        merge_approved()  # 用户已批准的新片先并入片库，今天就有机会出现
    os.makedirs(DAYS_DIR, exist_ok=True)
    target = os.path.join(DAYS_DIR, f"{today.isoformat()}.json")

    # 幂等：已存在且今天的文件能过 build 校验（且不是 force）→ 直接跳过
    if os.path.exists(target) and not args.force and not args.fetch_only:
        ok, errs, _ = run_build_check()
        exists_ok = not any(e.startswith(f"{today.isoformat()}.json") for e in errs)
        if ok or exists_ok:
            log(f"{target} 已存在且校验通过，跳过（要重写加 --force）")
            return 0

    hist = load_history(today)
    log(f"=== Smile Words auto update {today.isoformat()} ===")
    log("抓取 RSS 候選…")
    cands = collect_candidates(today, hist["urls"])
    log(f"共 {len(cands)} 條候選")
    if len(cands) < 8:
        log("候選新聞不足（<8），放棄")
        return 1
    if args.fetch_only:
        for c in cands:
            print(c["cid"], c["cat"], c["date"], c["feed"], "|", c["title"], "|", c["url"])
        return 0

    gem = Gemini()
    bank = load_bank()
    if len(bank) < 2:
        log("quotes_bank.json 少於 2 部電影，無法生成電影欄目")
        return 1
    picks = pick_movies(bank, today, n=2)
    for film, idxs in picks:
        log(f"  今日電影：{film['title']}，台詞 {idxs}")
    errors_note = []

    log("第 1 步：選新聞 + 分級改寫…")
    try:
        st1 = stage1_news(gem, today, cands, hist)
        st1["news"] = [n for n in st1.get("news", []) if n.get("cid") in {c["cid"] for c in cands}]
        if not st1["news"]:
            raise RuntimeError("模型沒有選出有效新聞")
    except Exception as e:
        log(f"第 1 步失敗：{e}")
        return 1

    log("第 2 步：新聞插畫…")
    st2 = {"arts": []}
    try:
        st2 = stage2_art(gem, st1["news"])
    except Exception as e:
        log(f"第 2 步失敗（將使用兜底 SVG）：{e}")

    log("第 3 步：電影…")
    try:
        st3 = stage3_movies(gem, today, picks)
    except Exception as e:
        log(f"第 3 步失敗：{e}")
        return 1

    log("第 4 步：每日句型…")
    try:
        st4 = stage4_pattern(gem, st1["news"])
    except Exception as e:
        log(f"第 4 步失敗：{e}")
        st4 = {"pattern": {}}

    log("第 5 步：小測驗…")
    try:
        st5 = stage5_quiz(gem, st1["news"])
    except Exception as e:
        log(f"第 5 步失敗：{e}")
        st5 = {"quiz": {}}

    try:
        day = assemble_day(today, st1, st2, st3, st4, st5, cands, picks)
    except Exception as e:
        log(f"組裝 day 檔失敗：{e}")
        return 1
    autofix(day)

    with open(target, "w", encoding="utf-8") as f:
        json.dump(day, f, ensure_ascii=False, indent=1)
        f.write("\n")

    ok, errs, out = run_build_check()
    rounds = 0
    while not ok and rounds < 3:
        rounds += 1
        log(f"build.py --check 未通過（第 {rounds} 輪修復），錯誤 {len(errs)} 條：")
        for e in errs[:12]:
            log(f"   - {e}")
        actionable = [e for e in errs if not (e.startswith(f"{today.isoformat()}.json") and "needs 3 to 5 news stories" in e)]
        if actionable:
            try:
                fix = repair(gem, today, day, actionable)
                apply_repair(day, fix or {})
            except Exception as e:
                log(f"修復調用失敗：{e}")
        autofix(day)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(day, f, ensure_ascii=False, indent=1)
            f.write("\n")
        ok, errs, out = run_build_check()

    if not ok:
        log("多輪修復後仍未通過 build.py --check：")
        for e in errs[:20]:
            log(f"   - {e}")
        if args.dry_run:
            dest = os.path.join("/tmp", f"smile-words-FAILED-{today.isoformat()}.json")
            os.replace(target, dest)
            log(f"dry-run 失敗：半成品已移到 {dest} 供排查，倉庫保持乾淨")
        else:
            os.remove(target)
            log("已刪除未通過的 day 檔，倉庫保持乾淨")
        return 1

    log(f"✅ {today.isoformat()}.json 通過 build.py 校驗（修復 {rounds} 輪，Gemini 呼叫 {gem.calls} 次）")
    if args.dry_run:
        dest = os.path.join("/tmp", f"smile-words-preview-{today.isoformat()}.json")
        os.replace(target, dest)
        log(f"dry-run：day 檔已移到 {dest}（未修改 index.html / archive）")
        return 0

    log("執行完整 build（生成 index.html 與 archive）…")
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "build.py")], cwd=ROOT,
                       capture_output=True, text=True)
    print(p.stdout.strip())
    if p.returncode != 0:
        print(p.stderr.strip())
        os.remove(target)
        return 1
    return 0


def selftest():
    assert clean_url("https://www.bbc.com/news/articles/c123?at_medium=RSS&at_campaign=rss") == "https://www.bbc.com/news/articles/c123"
    assert clean_url("https://example.com/a?utm_source=x#top") == "https://example.com/a"
    assert clean_url("https://example.com/a?id=3") is None
    assert clean_url("http://example.com/a") == "https://example.com/a"
    assert clean_url("not a url") is None
    svg = fallback_art_svg("科學 Science")
    errs = []
    B.check_svg(svg, "test", errs)
    assert errs == [], errs
    svg2 = fallback_poster_svg("Casablanca")
    errs = []
    B.check_svg(svg2, "test", errs)
    assert errs == [], errs
    assert looks_like_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert looks_like_json("oops") is None
    xml = """<rss><channel><item><title>Hello world title here</title><link>https://x.com/a?at_medium=rss</link>
    <pubDate>Sat, 20 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Some summary&lt;/p&gt;</description></item></channel></rss>"""
    items = parse_feed(xml, "x.com")
    assert len(items) == 1 and items[0]["title"] == "Hello world title here", items
    assert items[0]["date"] == datetime.date(2026, 12, 20), items[0]["date"]
    assert "Some summary" in items[0]["summary"]
    assert strip_tags("<p>a <b>b</b> &amp; c</p>") == "a b & c"

    # --- movie rotation, pending review
    import tempfile
    tmp = tempfile.mkdtemp()
    bank = [{"title": f"F{i}", "year": 1950, "lines": [{"en": f"Line {i} a is a short one.", "zh": "z", "speaker": "s"},
                                                    {"en": f"Line {i} b is long enough to stand alone here ok.", "zh": "z", "speaker": "s"}]}
            for i in range(5)]
    d = datetime.date(2027, 1, 10)
    p1 = pick_movies(bank, d, days_dir=tmp)
    assert len(p1) == 2 and p1 == pick_movies(bank, d, days_dir=tmp), "same day, same picks"
    assert p1[0][1] == [0, 1], p1  # short first line gets a second line
    # show F-picked films yesterday -> today must pick others; then line rotation moves on
    shown = [m["title"] for m, _ in p1]
    save_json(os.path.join(tmp, "2027-01-09.json"), {"date": "2027-01-09", "movies": [
        {"title": t, "lines": [bank[int(t[1:])]["lines"][0]]} for t in shown]})
    p2 = pick_movies(bank, d, days_dir=tmp)
    assert not {m["title"] for m, _ in p2} & set(shown), p2
    save_json(os.path.join(tmp, "2027-01-08.json"), {"date": "2027-01-08", "movies": [
        {"title": m["title"], "lines": [m["lines"][0]]} for m in bank]})
    p3 = pick_movies(bank, datetime.date(2027, 1, 11), days_dir=tmp)
    assert all(idx[0] == 1 for _, idx in p3), p3  # unused line 1 comes before line 0
    newf = dict(bank[0], title="New One", release="2027-01-20")
    p4 = pick_movies(bank + [newf], datetime.date(2027, 1, 11), days_dir=tmp)
    assert p4[0][0]["title"] == "New One", p4
    mv = assemble_movie({"title": "New One", "line_indexes": [1], "plot_zh": "x"}, {"new one": newf})
    assert mv["release"] == "2027-01-20" and "classic" not in mv and mv["lines"][0]["en"].startswith("Line 0 b")
    mv = assemble_movie({"title": "F1", "line_indexes": [0]}, {"f1": bank[1]})
    assert mv["classic"] is True and mv["year"] == 1950
    assert line_indexes_for({"lines": [bank[2]["lines"][1]]}, bank[2]) == [1]
    assert teachable("Rosebud.") and teachable("We rob banks.") and not teachable("How do I look?")
    assert line_on_page("You\u2019re gonna need a bigger boat.", "<p>Brody: \u201cYou're  gonna need a BIGGER boat.\u201d</p>")
    assert not line_on_page("You're gonna need a bigger ship.", "You're gonna need a bigger boat.")
    bpath, ppath = os.path.join(tmp, "bank.json"), os.path.join(tmp, "pending.json")
    save_json(bpath, bank)
    save_json(ppath, {"pending": [dict(newf, status="approved", proposed_on="x", checked_on="x", note=""),
                                  dict(newf, title="Wait", status="pending")]})
    assert merge_approved(bpath, ppath) == 1
    nb = json.load(open(bpath, encoding="utf-8"))
    assert nb[-1]["title"] == "New One" and "status" not in nb[-1] and nb[-1]["release"] == "2027-01-20"
    assert [e["title"] for e in load_pending(ppath)["pending"]] == ["Wait"]
    assert merge_approved(bpath, ppath) == 0

    # the real bank, if present, must be usable
    real = load_bank()
    if real:
        seen = set()
        for m in real:
            assert m.get("title") and m["title"].lower() not in seen, m.get("title")
            seen.add(m["title"].lower())
            assert m.get("lines") and all(ln.get("en") and ln.get("zh") and ln.get("speaker") for ln in m["lines"]), m["title"]
            assert m.get("release") or isinstance(m.get("year"), int), m["title"]
            assert not m.get("source_url") or re.fullmatch(r"https://[^\s?#]+", m["source_url"]), m["title"]
            assert any(teachable(ln["en"]) for ln in m["lines"]), f"{m['title']}: 台詞全是 A1 基礎詞，網站標不出生詞"
        print(f"quotes_bank.json OK: {len(real)} films, {sum(len(m['lines']) for m in real)} lines")
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
