#!/usr/bin/env python3
"""Keeps the page's translations (src/i18n/de.json, es.json, fr.json) in step with src/i18n/en.json.

The translating itself is done locally, right before a release, with Claude Code and no API key:

  translate.py --check  lists the texts that are new or whose English changed; exit 1 if there are any.
                        The release workflow runs this and stops when something is left to translate.
  (translate the listed keys in de.json, es.json and fr.json)
  translate.py --done   checks that every text is there with the same {placeholders}, drops texts that
                        are gone and notes the English texts as translated (ci/i18n.lock.json).

How to translate: short and natural, the way a well-made app is worded, not word for word. German and
Spanish address the reader informally (du, tú), French uses vous. {placeholders}, "SoundTouch", URLs and
symbols such as ⋮ and … stay as they are. Quotation marks of the language. The same word for the same
thing as in the existing translations.
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
I18N = os.path.join(ROOT, "src", "i18n")
LOCK = os.path.join(ROOT, "ci", "i18n.lock.json")
LANGUAGES = ("de", "es", "fr")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def placeholders(text):
    return sorted(re.findall(r"\{\w+\}", text))


def main():
    source, lock = load(os.path.join(I18N, "en.json")), load(LOCK)
    texts = {lang: load(os.path.join(I18N, lang + ".json")) for lang in LANGUAGES}

    if "--done" in sys.argv:
        wrong = ["%s %s: %s" % (lang, k, "missing" if k not in texts[lang] else "placeholders differ from the English text")
                 for lang in LANGUAGES for k in source
                 if k not in texts[lang] or placeholders(texts[lang][k]) != placeholders(source[k])]
        if wrong:
            sys.exit("\n".join(wrong))
        for lang in LANGUAGES:  # in the order of en.json, without texts that are gone
            save(os.path.join(I18N, lang + ".json"), {k: texts[lang][k] for k in source})
        save(LOCK, source)
        return print("translations are up to date")

    changed = [k for k in source if lock.get(k) != source[k]]
    stale = False
    for lang in LANGUAGES:
        keys = [k for k in source if k in changed or k not in texts[lang]]
        if keys:
            stale = True
            print("%s: %d to translate" % (lang, len(keys)))
            for k in keys:
                print("  %s: %s" % (k, json.dumps(source[k], ensure_ascii=False)))
    if stale:
        sys.exit("Translate these locally, run ci/translate.py --done, commit and push; then release.")
    if lock != source:  # only texts that were removed
        sys.exit("Texts were removed: run ci/translate.py --done, commit and push; then release.")
    print("translations are up to date")


if __name__ == "__main__":
    main()
