#!/usr/bin/env python3
"""Build the Smile Words (formerly 每日英文角) site from data/days/*.json.

Usage:
  python3 tools/build.py                  # check every day file, then write index.html and archive/*.html
  python3 tools/build.py --check          # only check, write nothing
  python3 tools/build.py --artifact OUT   # also write a single-file copy of the latest day for the Claude artifact
                                          # (archive links point to the public site)

The script stops with a list of problems if a day file breaks the rules in README.md.
"""
import argparse
import csv
import datetime
import glob
import html
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEVELS = ["A2", "B1", "B2", "C1"]
LEVEL_ORDER = {l: i for i, l in enumerate(["A1", "A2", "B1", "B2", "C1", "C2"])}
SITE_URL = "https://suetwaismile-dev.github.io/daily-english-corner/"
WEEKDAYS = "一二三四五六日"


def esc(s):
    return html.escape(str(s), quote=True)


def load_cefr():
    table = {}
    for name in ("cefrj-vocabulary-profile-1.5.csv", "octanove-vocabulary-profile-c1c2-1.0.csv"):
        path = os.path.join(ROOT, "tools", "cefr", name)
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for head in row["headword"].split("/"):
                    table.setdefault(head.strip().lower(), set()).add(row["CEFR"].strip())
    return table


CEFR = load_cefr()


def load_dict():
    """Trimmed ECDICT (tools/dict/ecdict-lite.tsv): headword -> (phonetic, zh), plus inflected form -> headword."""
    entries, forms = {}, {}
    path = os.path.join(ROOT, "tools", "dict", "ecdict-lite.tsv")
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 3:
                continue
            w, ph, zh = parts[0], parts[1], parts[2]
            entries[w] = (ph, zh)
            for x in (parts[3].split(",") if len(parts) > 3 and parts[3] else []):
                forms.setdefault(x, w)
    return entries, forms


DICT, FORMS = load_dict()


def lookup(token):
    t = token.lower().strip("'’-")
    if not t:
        return None
    cands = [t]
    if t.endswith("'s") or t.endswith("’s"):
        cands.append(t[:-2])
    if t in FORMS:
        cands.append(FORMS[t])
    for suf, rep in (("ies", "y"), ("es", ""), ("s", ""), ("ied", "y"), ("ed", ""), ("ed", "e"), ("ing", ""), ("ing", "e"), ("ly", "")):
        if t.endswith(suf) and len(t) > len(suf) + 2:
            cands.append(t[: -len(suf)] + rep)
    if t in DICT and t in FORMS and FORMS[t] in DICT:
        ph, zh = DICT[t]
        if not ph or re.search(r"[A-Za-z]+的[^，；,）)]{0,8}(複數|過去|分詞|第三人稱|比較級|最高級)", zh):
            cands.insert(0, FORMS[t])  # an inflected form: show its base word instead
    for c in cands:
        if c in DICT:
            ph, zh = DICT[c]
            return [c, ph, zh]
    return None


def glossary(day):
    texts = []
    for item in day["news"]:
        for block in item["levels"].values():
            texts.append(block["en"].replace("**", ""))
    for mv in day["movies"]:
        texts += [ln["en"] for ln in mv["lines"]]
    gl = {}
    for t in texts:
        for tok in re.findall(r"[A-Za-z][A-Za-z'’-]*", t):
            k = tok.lower().replace("’", "'")
            if k not in gl:
                hit = lookup(k)
                if hit:
                    gl[k] = hit
    return gl


def list_levels(word):
    """Levels the word lists give for a headword (any part of speech)."""
    return CEFR.get(word.strip().lower(), set())


def bold_markup(text):
    """Escape text and turn **word** into <b>word</b>."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(text))


def marked_words(text):
    return [m.lower() for m in re.findall(r"\*\*(.+?)\*\*", text)]


def check_svg(svg, where, errors):
    if not isinstance(svg, str) or not svg.strip().startswith("<svg") or not svg.strip().endswith("</svg>"):
        errors.append(f"{where}: art must be one inline <svg>…</svg>")
        return
    low = svg.lower()
    for bad in ("<script", "<image", "href=", "http:", "https:", "<foreignobject", "onload", "onclick"):
        if bad in low:
            errors.append(f"{where}: art may not contain {bad!r} (self-drawn shapes only, nothing loaded from the web)")


def check_word(wd, level, where, errors, warnings):
    for key in ("w", "ipa", "pos", "zh"):
        if not wd.get(key):
            errors.append(f"{where}: word is missing '{key}'")
    if wd.get("ipa") and not re.fullmatch(r"/[^/]+/", wd["ipa"]):
        errors.append(f"{where}: ipa should look like /.../")
    head = wd.get("head", wd.get("w", ""))
    found = list_levels(head)
    if found:
        if level not in found:
            errors.append(f"{where}: '{head}' is {'/'.join(sorted(found, key=LEVEL_ORDER.get))} in the word lists, not {level}. "
                          f"Move it to that level or pick another word.")
        if wd.get("est"):
            warnings.append(f"{where}: '{head}' is in the word lists; 'est' is not needed")
            wd["est"] = False
    elif not wd.get("est"):
        warnings.append(f"{where}: '{head}' is not in the word lists; marked as estimated (*)")
        wd["est"] = True


def check_day(path, day, errors, warnings):
    name = os.path.basename(path)
    date = day.get("date", "")
    if name != f"{date}.json":
        errors.append(f"{name}: 'date' must match the file name")
    try:
        page_date = datetime.date.fromisoformat(date)
    except ValueError:
        errors.append(f"{name}: bad date {date!r}")
        return
    news = day.get("news", [])
    for lv in LEVELS:
        n = sum(1 for item in news if lv in item.get("levels", {}))
        if not 3 <= n <= 5:
            errors.append(f"{name}: level {lv} needs 3 to 5 news stories, found {n}")
    seen_urls = {}
    for i, item in enumerate(news):
        where = f"{name} news[{i}]"
        src = item.get("source", {})
        url = src.get("url", "")
        if not re.fullmatch(r"https://[^\s?#]+", url):
            errors.append(f"{where}: source.url must be the https address of the article itself, with no ? or #")
        if url in seen_urls:
            errors.append(f"{where}: same source.url as news[{seen_urls[url]}]; each story links to its own article")
        seen_urls[url] = i
        for key in ("name", "title", "date"):
            if not src.get(key):
                errors.append(f"{where}: source.{key} is missing")
        if not item.get("tag"):
            errors.append(f"{where}: tag is missing")
        check_svg(item.get("art"), where, errors)
        levels = item.get("levels", {})
        if not levels:
            errors.append(f"{where}: story has no levels")
        for lv in levels:
            if lv not in LEVELS:
                errors.append(f"{where}: unknown level {lv}")
        for lv in LEVELS:
            block = levels.get(lv)
            w2 = f"{where} {lv}"
            if block is None:
                continue  # this story is not used at this level
            for key in ("title", "en", "zh"):
                if not block.get(key):
                    errors.append(f"{w2}: '{key}' is missing")
            words = block.get("words", [])
            if len(words) < 2:
                errors.append(f"{w2}: needs at least 2 words")
            marks = set(marked_words(block.get("en", "")))
            for j, wd in enumerate(words):
                check_word(wd, lv, f"{w2} word '{wd.get('w', j)}'", errors, warnings)
                forms = {f.lower() for f in [wd.get("w", "")] + wd.get("forms", [])}
                if not forms & marks:
                    errors.append(f"{w2}: word '{wd.get('w')}' is not marked with **…** in 'en' (add its form to 'forms' if it appears inflected)")
            known = set()
            for wd in words:
                known |= {f.lower() for f in [wd.get("w", "")] + wd.get("forms", [])}
            for m in marks - known:
                errors.append(f"{w2}: **{m}** is bold in 'en' but is not in 'words'")
    movies = day.get("movies", [])
    if not movies:
        errors.append(f"{name}: no movies")
    for i, mv in enumerate(movies):
        where = f"{name} movie '{mv.get('title', i)}'"
        for key in ("title", "genre", "meta", "plot_zh", "source"):
            if not mv.get(key):
                errors.append(f"{where}: '{key}' is missing")
        if mv.get("classic"):
            if not isinstance(mv.get("year"), int):
                errors.append(f"{where}: classic films need 'year'")
        else:
            try:
                datetime.date.fromisoformat(mv.get("release", ""))
            except ValueError:
                errors.append(f"{where}: new films need 'release' as YYYY-MM-DD (US release day)")
        if mv.get("source_url") and not re.fullmatch(r"https://[^\s?#]+", mv["source_url"]):
            errors.append(f"{where}: source_url must be https with no ? or #")
        check_svg(mv.get("poster"), where, errors)
        lines = mv.get("lines", [])
        if not lines:
            errors.append(f"{where}: needs at least one original line")
        for ln in lines:
            for key in ("en", "zh", "speaker"):
                if not ln.get(key):
                    errors.append(f"{where}: a line is missing '{key}'")
        alltext = " ".join(ln.get("en", "") for ln in lines).lower()
        words = mv.get("words", {})
        for lv, wl in words.items():
            if lv not in LEVELS:
                errors.append(f"{where}: unknown level {lv}")
                continue
            for wd in wl:
                check_word(wd, lv, f"{where} {lv} word '{wd.get('w')}'", errors, warnings)
                match = wd.get("match", wd.get("w", "")).lower()
                if match not in alltext:
                    errors.append(f"{where}: '{match}' does not appear in the film's lines")
        if not any(words.get(lv) for lv in LEVELS):
            errors.append(f"{where}: no words at any level")
    for lv in LEVELS:
        if not any(mv.get("words", {}).get(lv) for mv in movies):
            warnings.append(f"{name}: no film has {lv} words; the {lv} page will have no movie section")
    quiz = day.get("quiz", {})
    for lv in LEVELS:
        qs = quiz.get(lv, [])
        if len(qs) < 3:
            errors.append(f"{name}: quiz {lv} needs 3 questions")
        for q in qs:
            if len(q.get("opts", [])) < 2 or not isinstance(q.get("ok"), int) or not 0 <= q["ok"] < len(q.get("opts", [])):
                errors.append(f"{name}: quiz {lv} question {q.get('q', '')!r} has bad opts/ok")
            if "**" not in q.get("q", ""):
                errors.append(f"{name}: quiz {lv} question should bold the tested word with **…**")
    check_pattern(name, day, errors, warnings)


# ---------- sentences: daily pattern and dictation ----------

SENT_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-Z"“‘\'])')
DICT_RANGE = {"A2": (5, 14), "B1": (6, 18), "B2": (8, 24), "C1": (8, 30)}


def sentences(text):
    return [x.strip() for x in SENT_SPLIT.split(text.replace("**", "")) if x.strip()]


def dict_tokens(text):
    """Same tokenising as the page's checker: case, punctuation and number commas don't count."""
    t = text.lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"(\d),(?=\d{3}\b)", r"\1", t)
    return re.findall(r"[a-z0-9]+(?:['.][a-z0-9]+)*", t)


def pattern_story(day, lv):
    s = day.get("pattern", {}).get(lv, {}).get("sentence", "")
    for n in day.get("news", []):
        b = n.get("levels", {}).get(lv)
        if b and s and s in sentences(b.get("en", "")):
            return n
    return None


def dictation_items(day, lv):
    """Up to 3 sentences from this level's news, one per story first, shorter and number-free ones preferred."""
    skip = day.get("pattern", {}).get(lv, {}).get("sentence")
    lo, hi = DICT_RANGE[lv]
    ranked = []
    si = 0
    for n in day["news"]:
        b = n["levels"].get(lv)
        if not b:
            continue
        c = [x for x in sentences(b["en"]) if x != skip and lo <= len(dict_tokens(x)) <= hi]
        c.sort(key=lambda x: bool(re.search(r"\d", x)))
        for r, x in enumerate(c):
            ranked.append((bool(re.search(r"\d", x)), r, si, x))
        si += 1
    ranked.sort(key=lambda t: t[:3])
    picks = [t[3] for t in ranked[:3]]
    order = {t[3]: (t[2], t[1]) for t in ranked}
    return sorted(picks, key=lambda x: order[x])


def check_pattern(name, day, errors, warnings):
    pats = day.get("pattern", {})
    for lv in LEVELS:
        p = pats.get(lv)
        where = f"{name} pattern {lv}"
        if not p:
            errors.append(f"{where}: missing (one sentence per level; see README, Daily sentence pattern)")
            continue
        for key in ("sentence", "name", "explain"):
            if not p.get(key):
                errors.append(f"{where}: '{key}' is missing")
        sent = p.get("sentence", "")
        if sent and not pattern_story(day, lv):
            errors.append(f"{where}: 'sentence' must be one whole sentence copied exactly from a {lv} news text (without the ** marks)")
        parts = p.get("parts", [])
        if len(parts) < 2:
            errors.append(f"{where}: 'parts' needs at least 2 chunks")
        for pt in parts:
            if not pt.get("t") or not pt.get("r"):
                errors.append(f"{where}: every part needs 't' (the words) and 'r' (its role)")
        if parts and " ".join(pt.get("t", "") for pt in parts) != sent:
            errors.append(f"{where}: the parts' 't' joined with single spaces must equal 'sentence' exactly")
        ex = p.get("examples", [])
        if len(ex) < 2:
            errors.append(f"{where}: needs at least 2 'examples'")
        for e in ex:
            if not e.get("en") or not e.get("zh"):
                errors.append(f"{where}: every example needs 'en' and 'zh'")
    for lv in LEVELS:
        try:
            k = len(dictation_items(day, lv))
        except (KeyError, TypeError):
            continue
        if k == 0:
            errors.append(f"{name}: no {lv} news sentence fits dictation ({DICT_RANGE[lv][0]}–{DICT_RANGE[lv][1]} words)")
        elif k < 3:
            warnings.append(f"{name}: only {k} dictation sentence(s) at {lv}")


# ---------- rendering ----------

def date_label(d):
    return f"{d.year} 年 {d.month} 月 {d.day} 日（星期{WEEKDAYS[d.weekday()]}）"


def word_li(wd, lv):
    star = "*" if wd.get("est") else ""
    emoji = (wd.get("emoji", "") + " ") if wd.get("emoji") else ""
    en = f"　= {esc(wd['en'])}" if wd.get("en") else ""
    note = f"　{esc(wd['note'])}" if wd.get("note") else ""
    return (f'<li class="wd" data-w="{esc(wd["w"])}" data-zh="{esc(wd["zh"])}" data-ipa="{esc(wd["ipa"])}" data-lvl="{lv}">'
            f'<span class="head"><span class="w">{emoji}{esc(wd["w"])}</span><span class="ipa">{esc(wd["ipa"])}</span>'
            f'<span class="p">{esc(wd["pos"])}</span><span class="lvb" title="CEFR 等級{"（估計）" if star else ""}">{lv}{star}</span></span>'
            f'<span class="mean">{esc(wd["zh"])}{en}{note}</span></li>')


def highlight(line, words):
    out = esc(line)
    for wd in sorted(words, key=lambda w: -len(w.get("match", w["w"]))):
        m = esc(wd.get("match", wd["w"]))
        out = re.sub(r"(?<![A-Za-z<])(" + re.escape(m) + r")(?![A-Za-z>])", r"<b>\1</b>", out, flags=re.I)
    return out


PER_LEVEL = ("news", "pattern", "movies", "dictation", "quiz")


def toc(lv, here):
    items = [("news", "📰 新聞"), ("pattern", "✍️ 句型"), ("movies", "🎬 電影"), ("dictation", "🎧 聽寫"), ("quiz", "🧠 測驗"),
             ("mywords", "⭐ 生詞本"), ("archive", "📅 往日內容"), ("install", "📲 主畫面")]
    parts = ['<nav class="toc" aria-label="本頁目錄"><span>跳到：</span>']
    for key, label in items:
        if lv is None and key in PER_LEVEL:
            target = f"#{key}"  # rewritten by script below to the chosen level
        else:
            target = f"#{key}-{lv}" if key in PER_LEVEL else f"#{key}"
        if key == here:
            parts.append(f"<b>{label}</b>")
        else:
            parts.append(f'<a href="{target}" data-sec="{key}">{label}</a>')
    parts.append('<a href="#top">⬆ 回頂端</a></nav>')
    return "".join(parts)


def render_news(item, lv):
    b = item["levels"][lv]
    src = item["source"]
    words = "".join(word_li(w, lv) for w in b["words"])
    return (f'<article class="card news-card"><span class="tag">{esc(item["tag"])}</span><button class="readall" type="button">▶ 朗讀全文</button>{item["art"]}'
            f'<h3>{esc(b["title"])}</h3><p class="en">{bold_markup(b["en"])}</p><p class="zh">{esc(b["zh"])}</p>'
            f'<details><summary>看答案：{len(b["words"])} 個生詞</summary><ul class="words">{words}</ul></details>'
            f'<a class="srclink" href="{esc(src["url"])}" target="_blank" rel="noopener">📎 原文出處：{esc(src["name"])}「{esc(src["title"])}」{esc(src["date"])} ↗</a>'
            f'</article>')


def render_movie(mv, lv, page_date):
    words = mv["words"][lv]
    if mv.get("classic"):
        tag = f'<span class="tag">{esc(mv["genre"])}</span><span class="tag">經典老片・{mv["year"]}</span>'
    else:
        rd = datetime.date.fromisoformat(mv["release"])
        when = f"{rd.month}/{rd.day}"
        if rd > page_date:
            tag = f'<span class="tag">{esc(mv["genre"])}</span><span class="tag soon">即將上映・{when}</span>'
        else:
            tag = f'<span class="tag">{esc(mv["genre"])}</span><span class="tag">已上映・{when}</span>'
    lines = "".join(
        f'<div class="line"><p class="en">“{highlight(ln["en"], words)}”</p><p class="zh">{esc(ln["speaker"])}：「{esc(ln["zh"])}」</p></div>'
        for ln in mv["lines"])
    wl = "".join(word_li(w, lv) for w in words)
    src = esc(mv["source"])
    if mv.get("source_url"):
        src = f'<a href="{esc(mv["source_url"])}" target="_blank" rel="noopener">{src}</a>'
    return (f'<article class="card movie"><div class="poster">{mv["poster"]}</div><div>{tag}'
            f'<h3>{esc(mv["title"])} {esc(mv.get("zh_title", ""))}</h3><p class="meta">{esc(mv["meta"])}</p>'
            f'<p class="zh" style="margin-bottom:0;">{esc(mv["plot_zh"])}</p>{lines}'
            f'<details><summary>看答案：{len(words)} 個生詞</summary><ul class="words">{wl}</ul></details>'
            f'<p class="src">台詞出處：{src}</p></div></article>')


def movie_group(page_date, mv):
    if mv.get("classic"):
        return "classic"
    return "soon" if datetime.date.fromisoformat(mv["release"]) > page_date else "now"


def render_pattern(day, lv):
    p = day["pattern"][lv]
    story = pattern_story(day, lv)
    title = story["levels"][lv]["title"]
    chunks = "".join(f'<span class="pt"><span class="pt-t">{esc(pt["t"])}</span><span class="pt-r">{esc(pt["r"])}</span></span>'
                     for pt in p["parts"])
    notes = "".join(f'<li><b>{esc(pt["t"].rstrip(",.;:"))}</b>　{esc(pt["n"])}</li>' for pt in p["parts"] if pt.get("n"))
    exs = "".join(f'<li><p class="en">{esc(e["en"])} <button class="mini" type="button" data-say="{esc(e["en"])}" aria-label="唸出例句">🔊</button></p>'
                  f'<p class="zh">{esc(e["zh"])}</p></li>' for e in p["examples"])
    name_zh = f'<span class="pt-nz">{esc(p["name_zh"])}</span>' if p.get("name_zh") else ""
    tip = f'<p class="pt-tip">💡 {esc(p["tip"])}</p>' if p.get("tip") else ""
    notes_html = f'<ul class="pt-notes">{notes}</ul>' if notes else ""
    return (f'<section class="wrap" id="pattern-{lv}"><div class="sec-title"><h2>✍️ 每日句型</h2><span>從今天 {lv} 程度的新聞挑一句，拆開來看</span></div>'
            f'<article class="card pattern-card"><p class="pt-name"><span class="tag">句型</span><b>{esc(p["name"])}</b>{name_zh}</p>'
            f'<div class="pt-sent">{chunks}<button class="mini" type="button" data-say="{esc(p["sentence"])}" aria-label="唸出這句">🔊</button></div>'
            f'{notes_html}<p class="pt-explain">{esc(p["explain"])}</p>'
            f'<h4 class="pt-h">換個情境用用看</h4><ul class="pt-ex">{exs}</ul>{tip}'
            f'<p class="src">出自今天的新聞〈{esc(title)}〉。例句是我另外寫的。</p></article>'
            + toc(lv, "pattern") + "</section>")


def render_dictation(day, lv):
    items = []
    for k, sent in enumerate(dictation_items(day, lv), 1):
        n = len(dict_tokens(sent))
        items.append(
            f'<li class="dict" data-s="{esc(sent)}"><div class="drow"><span class="dno">第 {k} 句・{n} 個詞</span>'
            f'<button class="btn dplay" type="button">▶ 播放</button><button class="btn dslow" type="button">🐢 慢速</button></div>'
            f'<textarea class="dinput" rows="2" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" '
            f'placeholder="聽完把句子打在這裡" aria-label="第 {k} 句聽寫"></textarea>'
            f'<div class="drow"><button class="btn main dcheck" type="button">檢查</button><button class="btn dshow" type="button">看答案</button></div>'
            f'<div class="dout" hidden></div></li>')
    return (f'<section class="wrap" id="dictation-{lv}"><div class="sec-title"><h2>🎧 聽寫練習</h2><span>{lv} 程度・聽一句，打出來</span></div>'
            f'<div class="card"><p class="dhelp">按 ▶ 聽句子（可以重聽，🐢 是慢速），把聽到的英文打出來，再按「檢查」。大小寫和標點不算錯。句子都來自今天 {lv} 程度的新聞，先別偷看上面喔。</p>'
            f'<ol class="dlist">{"".join(items)}</ol></div>'
            + toc(lv, "dictation") + "</section>")


def render_level(day, lv, page_date):
    news_date = day.get("news_label", "")
    out = [f'<div class="lv" data-lv="{lv}">']
    out.append(f'<section class="wrap" id="news-{lv}"><div class="sec-title"><h2>📰 今日新聞</h2><span>{esc(news_date)}・{lv} 程度</span></div>')
    out += [render_news(n, lv) for n in day["news"] if lv in n["levels"]]
    out.append(f'<p class="src">這些新聞是按 {lv} 程度挑的，都是我照原報導、用 {lv} 程度的英文重寫的，點「原文出處」可以看原報導。</p>')
    out.append(toc(lv, "news") + "</section>")
    out.append(render_pattern(day, lv))
    films = [m for m in day["movies"] if m.get("words", {}).get(lv)]
    out.append(f'<section class="wrap" id="movies-{lv}"><div class="sec-title"><h2>🎬 電影台詞</h2><span>原台詞・標出 {lv} 程度的生詞</span></div>')
    if not films:
        out.append(f'<p class="muted">今天的電影台詞裡沒有 {lv} 程度的生詞，換個程度看看。</p>')
    groups = [("now", "已上映的新片"), ("classic", "經典老片"), ("soon", "即將上映（還沒上映，台詞來自預告片）")]
    for key, label in groups:
        g = [m for m in films if movie_group(page_date, m) == key]
        if g:
            out.append(f'<h3 class="subhead">{label}</h3>')
            out += [render_movie(m, lv, page_date) for m in g]
    if day.get("movie_note"):
        out.append(f'<p class="src">{esc(day["movie_note"])}</p>')
    out.append(toc(lv, "movies") + "</section>")
    out.append(render_dictation(day, lv))
    qs = day["quiz"][lv]
    items = []
    for q in qs:
        opts = "".join(f'<button class="opt" type="button"{" data-ok" if k == q["ok"] else ""}>{esc(o)}</button>' for k, o in enumerate(q["opts"]))
        items.append(f'<li>{bold_markup(q["q"])}<div class="opts">{opts}</div></li>')
    answers = "・".join(f'{k + 1} {esc(q["opts"][q["ok"]])}' for k, q in enumerate(qs))
    out.append(f'<section class="wrap" id="quiz-{lv}"><div class="sec-title"><h2>🧠 小測驗</h2><span>{lv} 程度・點選最接近的意思</span></div>'
               f'<div class="card"><ol class="quiz">{"".join(items)}</ol><p class="qscore" hidden></p>'
               f'<details style="margin-top:10px;"><summary>看答案</summary><p style="margin:8px 0 0;">{answers}</p></details></div>')
    out.append(toc(lv, "quiz") + "</section></div>")
    return "\n".join(out)


def archive_html(dates, current, link):
    by_month = {}
    for d in sorted(dates, reverse=True):
        by_month.setdefault(d[:7], []).append(d)
    parts = []
    for ym, ds in by_month.items():
        y, m = ym.split("-")
        parts.append(f'<p class="month">{int(y)} 年 {int(m)} 月</p><ul class="daylist">')
        for d in ds:
            dd = datetime.date.fromisoformat(d)
            label = f"{dd.month}/{dd.day}（{WEEKDAYS[dd.weekday()]}）"
            if d == current:
                parts.append(f'<li><b title="你正在看這一天">{label}</b></li>')
            else:
                parts.append(f'<li><a href="{esc(link(d))}">{label}</a></li>')
        parts.append("</ul>")
    if len(dates) == 1:
        parts.append('<p class="muted" style="margin:10px 0 0;font-size:.9rem;">今天是第一天，之後每天的內容會一天一天存在這裡。</p>')
    return "".join(parts)


def word_index(days):
    idx = {}
    for day in days:
        d = day["date"]
        for item in day["news"]:
            for lv, block in item["levels"].items():
                for wd in block["words"]:
                    k = (wd["w"].lower(), lv)
                    e = idx.setdefault(k, {"w": wd["w"], "zh": wd["zh"], "lv": lv, "d": []})
                    if d not in e["d"]:
                        e["d"].append(d)
        for mv in day["movies"]:
            for lv, wl in mv.get("words", {}).items():
                for wd in wl:
                    k = (wd["w"].lower(), lv)
                    e = idx.setdefault(k, {"w": wd["w"], "zh": wd["zh"], "lv": lv, "d": []})
                    if d not in e["d"]:
                        e["d"].append(d)
    out = sorted(idx.values(), key=lambda e: e["w"].lower())
    for e in out:
        e["d"].sort(reverse=True)
    return out


def head_links(base):
    """Manifest and icons. base is the path or URL of the site root, or None to leave them out."""
    if base is None:
        return '<meta name="theme-color" content="#1f2747">'
    return (f'<link rel="manifest" href="{base}manifest.webmanifest">'
            f'<link rel="icon" type="image/png" sizes="64x64" href="{base}icons/favicon-64.png">'
            f'<link rel="apple-touch-icon" href="{base}icons/apple-touch-icon.png">'
            '<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-title" content="Smile Words">'
            '<meta name="theme-color" content="#1f2747">')


def render_page(template, day, all_dates, latest, link, idx, day_links, sw="", base=None):
    page_date = datetime.date.fromisoformat(day["date"])
    buttons = "".join(f'<button type="button" data-lv="{l}">{l}</button>' for l in LEVELS)
    old = ""
    if day["date"] != latest:
        old = f'<p class="oldday">📅 這是往日內容。<a href="{esc(link(latest))}">回到今天的 Smile Words →</a></p>'
    page = template
    rep = {
        "{{TITLE}}": f"Smile Words・{page_date.month}/{page_date.day}",
        "{{DATE_LABEL}}": date_label(page_date),
        "{{COUNT_FALLBACK}}": "4 個程度，各有不同的新聞",
        "{{OLD_DAY_NOTE}}": old,
        "{{LEVEL_BUTTONS}}": buttons,
        "{{LEVEL_BLOCKS}}": "\n".join(render_level(day, lv, page_date) for lv in LEVELS),
        "{{TOC_MYWORDS}}": toc(None, "mywords"),
        "{{TOC_ARCHIVE}}": toc(None, "archive"),
        "{{TOC_INSTALL}}": toc(None, "install"),
        "{{SW}}": sw,
        "{{HEAD_LINKS}}": head_links(base),
        "{{ARCHIVE_LIST}}": archive_html(all_dates, day["date"], link),
        "{{WORD_INDEX}}": json.dumps(idx, ensure_ascii=False).replace("</", "<\\/"),
        "{{DAY_LINKS}}": json.dumps(day_links, ensure_ascii=False).replace("</", "<\\/"),
        "{{DATE}}": day["date"],
        "{{GLOSS}}": json.dumps(glossary(day), ensure_ascii=False).replace("</", "<\\/"),
    }
    for k, v in rep.items():
        page = page.replace(k, v)
    # level-less table-of-contents links (word book, archive) jump to the chosen level's sections
    page = page.replace("</body>", "<script>document.querySelectorAll('nav.toc a[data-sec]').forEach(function(a){var s=a.getAttribute('data-sec');if(s==='news'||s==='movies'||s==='quiz'){a.addEventListener('click',function(){a.setAttribute('href','#'+s+'-'+(document.documentElement.getAttribute('data-level')||'B1'));});}});</script>\n</body>", 1)
    if "{{" in page:
        raise SystemExit("template placeholder left unfilled: " + re.search(r"\{\{\w+\}\}", page).group(0))
    return page


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--artifact")
    args = ap.parse_args()
    paths = sorted(glob.glob(os.path.join(ROOT, "data", "days", "*.json")))
    if not paths:
        raise SystemExit("no data/days/*.json files")
    days, errors, warnings = [], [], []
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                day = json.load(f)
        except json.JSONDecodeError as e:
            errors.append(f"{os.path.basename(p)}: not valid JSON ({e})")
            continue
        check_day(p, day, errors, warnings)
        days.append(day)
    for w in warnings:
        print("note:", w)
    if errors:
        print("\nPROBLEMS (nothing was written):")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print(f"ok: {len(days)} day file(s) pass the checks")
    if args.check:
        return
    with open(os.path.join(ROOT, "tools", "template.html"), encoding="utf-8") as f:
        template = f.read()
    dates = [d["date"] for d in days]
    latest = max(dates)
    idx = word_index(days)
    os.makedirs(os.path.join(ROOT, "archive"), exist_ok=True)
    for day in days:
        d = day["date"]
        # archive copy: lives in archive/, so links are relative to that folder
        link_a = lambda x: "../index.html" if x == latest else f"{x}.html"
        links_a = {x: link_a(x) for x in dates}
        html_a = render_page(template, day, dates, latest, link_a, idx, links_a, "../sw.js", "../")
        with open(os.path.join(ROOT, "archive", f"{d}.html"), "w", encoding="utf-8") as f:
            f.write(html_a)
    day = next(x for x in days if x["date"] == latest)
    link_i = lambda x: "index.html" if x == latest else f"archive/{x}.html"
    links_i = {x: link_i(x) for x in dates}
    with open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_page(template, day, dates, latest, link_i, idx, links_i, "sw.js", ""))
    print(f"wrote index.html ({latest}) and {len(days)} archive page(s)")
    if args.artifact:
        link_x = lambda x: SITE_URL if x == latest else f"{SITE_URL}archive/{x}.html"
        links_x = {x: link_x(x) for x in dates}
        with open(args.artifact, "w", encoding="utf-8") as f:
            f.write(render_page(template, day, dates, latest, link_x, idx, links_x, "", SITE_URL))
        print(f"wrote artifact copy to {args.artifact}")


if __name__ == "__main__":
    main()
