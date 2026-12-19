# Smile Words

The site was called 每日英文角 (Daily English Corner) until 2026-12-19; the repository keeps its old name so the address stays the same.

每天的國際新聞（分 A2、B1、B2、C1 四個程度）、生詞中英對照和電影原台詞配對。

Live site: https://suetwaismile-dev.github.io/daily-english-corner/

The reader picks a level in the top right; the whole page (news, film words, quiz) switches to that level. Each level also has a daily sentence pattern (一句新聞好句拆解文法) and dictation practice (the page reads a sentence, the reader types it and sees what was misspelled). There is also a word book with spaced-repetition review and export (CSV and Anki), read-aloud for whole stories, tap-any-word Chinese meanings, an archive by date with word search, a ☰ section menu in the top-left corner, dark mode, and home-screen install with an offline cache (`sw.js`).

The page is generated. **Do not edit `index.html` or `archive/*.html` by hand**: write a day file and run the build.

## Daily update (what the morning run does)

1. Clone the repo (`git clone --depth 1`).
2. Write `data/days/YYYY-MM-DD.json` for today, following the format below. Never edit or delete older day files: they are the archive.
3. Run `python3 tools/build.py`. It checks every day file and stops with a list of problems if any rule below is broken. Fix the day file and run it again until it prints `ok`.
   It rewrites `index.html` (today) and `archive/YYYY-MM-DD.html` (every day, with the archive list and word search updated).
4. `git add data index.html archive && git commit -m "Daily update YYYY-MM-DD" && git push origin main`.
5. For the Claude artifact copy: `python3 tools/build.py --artifact /tmp/artifact.html` and publish that file. Its archive links point to the public site.

## Rules for content

- **News, chosen per level:** each level (`A2`, `B1`, `B2`, `C1`) shows 3 to 5 stories, picked to suit that level. Lighter, concrete stories (science, animals, health, everyday life) suit A2 and B1; politics, economics and diplomacy suit B2 and C1. A story can appear at one level or several: put a block under `levels` only for the levels that use it. The pool for the day is usually 5 to 7 stories.
- **Sources:** each story links to the article actually read for it, on that article's own site (`source.url`, https, no `?` or `#`). Two stories may not share a source URL; a briefing page that covers several stories is not a source for each of them. Facts in every level's text must come from that article. Prefer news from the last day or two; a lighter story for A2/B1 can be a little older, and its date shows on the page.
- **Each level block** is its own rewrite of the story in English suited to that level, with 2 to 4 target words of that level marked `**like this**` in `en`, plus a Traditional Chinese summary `zh`.
- **Word levels** come from the word lists in `tools/cefr/` (CEFR-J Wordlist 1.5 for A1–B2, Octanove C1/C2). The build checks each word: a listed word must sit at a level the list gives it. A word in neither list gets `"est": true` and shows as e.g. `C1*`; use that mainly for specialised words at C1. A phrase can name the listed word to check with `"head"` (e.g. `"in unison"` → `"head": "unison"`). If a word appears inflected in the text, list the form in `"forms"` (e.g. `"approved"`).
- **Films:** only original dialogue, quoted exactly, with its source named in `source` (and `source_url` when there is one, e.g. AFI's list). Never invent or paraphrase a line. New releases: lines from official trailers as quoted by a reputable outlet; `release` is the US release date (`YYYY-MM-DD`). A film whose release date is after the page date shows under 即將上映 automatically. Classic films: `"classic": true, "year": 1972`. Each film lists `words` per level; a film appears on a level's page only if it has words for that level, so aim for every level to have at least two films. `match` is the exact text to highlight in the line when it differs from `w` (e.g. `"consequences"`).
- **Pictures:** every news story (`art`, 320×110, `class="art"`) and film (`poster`, 96×132) has one simple self-drawn inline SVG of a generic subject. No posters, stills, characters, logos or anything loaded from the web; the build rejects `href`, `http`, `<image>` and `<script>` inside art.
- **Daily sentence pattern (`pattern`):** one sentence per level (`A2`, `B1`, `B2`, `C1`), copied exactly (without `**`) from that level's news text, chosen because it shows a grammar point or structure worth learning at that level (A2: a tense or simple structure; B1: relative clauses, conditionals, comparisons; B2: phrases like `by … to …`, participle clauses, inversion; C1: long sentences with inserted clauses). Use a different grammar point at each level, and don't repeat a point used in the last few days. `parts` splits the sentence into chunks in order (`t`, joined with single spaces, must equal `sentence`), each with its role `r` in Traditional Chinese (主語, 動詞・現在完成式, 關係子句・修飾 photos…) and an optional short note `n`. `explain` says in 1 to 3 Traditional Chinese sentences why the sentence is built this way. `examples` are 2 short sentences of your own using the same pattern in everyday situations, each with `zh`. `tip` (optional) is one common mistake to avoid.
- **Dictation:** nothing to write. The build picks up to 3 sentences per level from that level's news (5–14 words at A2 up to 8–30 at C1, number-free ones first, skipping the pattern sentence).
- **Quiz:** 3 questions per level testing that level's words; the tested word is bold with `**…**`; `ok` is the index of the right option.
- Chinese text on the page is Traditional Chinese.

## Day file format (`data/days/YYYY-MM-DD.json`)

See `data/days/2026-12-19.json` for a complete example.

```json
{
  "date": "2026-12-19",
  "news_label": "12 月 17–18 日的國際消息",
  "news": [
    {
      "id": "japan",
      "//": "this story is used at A2 and B1 only; other stories cover B2 and C1",
      "tag": "日本 Japan",
      "art": "<svg class=\"art\" viewBox=\"0 0 320 110\" role=\"img\" aria-label=\"…\">…</svg>",
      "source": {"name": "The Defense Post", "title": "Article headline", "date": "2026-12-18",
                 "url": "https://thedefensepost.com/2026/12/18/japan-new-defense-strategy/"},
      "levels": {
        "A2": {"title": "…", "en": "Text with **government** marked.", "zh": "中文摘要",
               "words": [{"w": "government", "ipa": "/ˈɡʌvərnmənt/", "pos": "n.", "zh": "政府",
                          "en": "the people who run a country", "emoji": "🏛️", "note": "optional extra"}]},
        "B1": {}
      }
    }
  ],
  "movies": [
    {
      "title": "The Godfather", "zh_title": "教父", "genre": "犯罪 Crime",
      "classic": true, "year": 1972,
      "meta": "導演 …・演員 …", "plot_zh": "一句話劇情",
      "poster": "<svg viewBox=\"0 0 96 132\" …>…</svg>",
      "lines": [{"en": "I'm gonna make him an offer he can't refuse.", "zh": "中文翻譯", "speaker": "角色（演員）"}],
      "source": "美國電影學會（AFI）「百年百大電影台詞」第 2 名",
      "source_url": "https://www.afi.com/afis-100-years-100-movie-quotes/",
      "words": {"A2": [{"w": "offer", "ipa": "/ˈɔːfər/", "pos": "n.", "zh": "提議、條件"}],
                "B1": [{"w": "refuse", "ipa": "/rɪˈfjuːz/", "pos": "v.", "zh": "拒絕"}]}
    }
  ],
  "movie_note": "optional line under the film section",
  "pattern": {
    "B1": {"sentence": "Researchers used over 23,000 photos that volunteers posted on the iNaturalist platform.",
           "name": "名詞 + that + 主語 + 動詞", "name_zh": "關係子句：用一整句話說明是「哪一個」",
           "parts": [{"t": "Researchers", "r": "主語"}, {"t": "used", "r": "動詞"},
                     {"t": "over 23,000 photos", "r": "受詞", "n": "over 在數字前面是「超過」"},
                     {"t": "that volunteers posted on the iNaturalist platform.", "r": "關係子句・修飾 photos"}],
           "explain": "1 to 3 sentences in Traditional Chinese.",
           "examples": [{"en": "This is the book that my teacher recommended.", "zh": "這是老師推薦的那本書。"},
                        {"en": "…", "zh": "…"}],
           "tip": "optional: one common mistake"},
    "A2": {}, "B2": {}, "C1": {}
  },
  "quiz": {
    "A2": [{"q": "Doctors are working to stop the **spread** of the disease.", "opts": ["擴散", "治療", "原因"], "ok": 0}],
    "B1": [], "B2": [], "C1": []
  }
}
```

New films use `"release": "2026-12-25"` instead of `classic`/`year`.

## Pronunciation

🔊 uses the phone's or computer's own English voice (Web Speech API) when the browser has one. When it has none (many in-app browsers, some Android phones with only a Chinese voice) or the voice doesn't start within 1.5 s, the page plays the word or line from Youdao Dictionary's audio (`dict.youdao.com/dictvoice`) instead. Keep the script in `tools/template.html` unchanged.

## Home-screen app

`manifest.webmanifest`, `icons/` (the user's chosen 深藍金圈 SW icon) and `sw.js` (offline cache) make the site installable. The build adds the manifest and icon links to every page. Don't change these in the daily update.

## Tap-a-word meanings

The build looks up every word of the news texts and film lines in `tools/dict/ecdict-lite.tsv` (trimmed ECDICT, MIT) and embeds those entries in the page. Nothing to do in the day file.

## What is stored in the reader's browser

Chosen level (`dec-level`), theme (`dec-theme`) and the word book with review dates (`dec-wordbook-v2`) live in `localStorage` on the reader's own device. Nothing is sent anywhere.

## Credits

Dictionary: ECDICT by Linwei, MIT License (`tools/dict/`).
Word levels: The CEFR-J Wordlist Version 1.5, compiled by Yukio Tono, Tokyo University of Foreign Studies (free for research and commercial use with citation); Octanove Vocabulary Profile C1/C2 1.0 by Octanove Labs, CC BY-SA 4.0. Both from https://github.com/openlanguageprofiles/olp-en-cefrj. See `tools/cefr/NOTICE.md`.
