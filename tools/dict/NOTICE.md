# Tap-a-word dictionary

`ecdict-lite.tsv` is a trimmed copy of ECDICT (https://github.com/skywind3000/ECDICT), MIT License, copyright Linwei (see `LICENSE-ECDICT.txt`).
Kept: about 41,000 common headwords (BNC/COCA rank up to 40,000, or tagged in Collins/Oxford/exam lists), the first two lines of each Chinese translation, the phonetic, and inflected forms. The Chinese was converted from Simplified to Traditional with OpenCC.
`tools/build.py` looks up every word in the day's news texts and film lines and embeds only those entries in the page.
