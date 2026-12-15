#!/usr/bin/env python3
"""Translates the page's texts (src/i18n/en.json) into the other languages; run at each release.

Only texts that are new, or whose English changed since the last run, are translated. A translation
corrected by hand in de.json, es.json or fr.json therefore stays until its English text changes.
ci/i18n.lock.json holds the English texts the translations were made from.

  translate.py          translate what is out of date (needs ANTHROPIC_API_KEY, pip install anthropic)
  translate.py --check  only report what is out of date, exit 1 if anything is
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
I18N = os.path.join(ROOT, "src", "i18n")
LOCK = os.path.join(ROOT, "ci", "i18n.lock.json")
LANGUAGES = {"de": "German", "es": "Spanish", "fr": "French"}
MODEL = "claude-opus-5-5"

STYLE = """You translate the texts of a small web page with which people at home set the six preset
buttons of their Bose SoundTouch speaker to internet radio stations.

- Write the way a well-made app in that language is worded: short, natural, not word for word.
- German and Spanish address the reader informally (du, tú), French uses vous.
- Keep every {placeholder} exactly as it is, and keep "SoundTouch", URLs and symbols such as ⋮ and … unchanged.
- Use the quotation marks of the language.
- Use the same word for the same thing as the existing translations do."""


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


def translate(source, existing, wanted):
    """wanted: language -> keys. Returns language -> {key: text}."""
    import anthropic

    langs = {lang: LANGUAGES[lang] for lang in wanted}
    schema = {"type": "object", "additionalProperties": False, "required": list(wanted),
              "properties": {lang: {"type": "object", "additionalProperties": False, "required": keys,
                                    "properties": {k: {"type": "string"} for k in keys}}
                             for lang, keys in wanted.items()}}
    prompt = ("All English texts of the page, by key:\n%s\n\nExisting translations:\n%s\n\n"
              "Translate these keys from English, per language code (%s):\n%s"
              % (json.dumps(source, ensure_ascii=False, indent=1),
                 json.dumps({lang: existing[lang] for lang in wanted}, ensure_ascii=False, indent=1),
                 ", ".join("%s = %s" % item for item in langs.items()),
                 json.dumps(wanted, ensure_ascii=False)))
    response = anthropic.Anthropic().beta.messages.create(
        model=MODEL, max_tokens=16000, system=STYLE,
        # a request declined by a safety filter is answered by another model instead of failing the release
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": prompt}])
    if response.stop_reason != "end_turn":
        sys.exit("translation stopped early: %s" % response.stop_reason)
    return json.loads(next(b.text for b in response.content if b.type == "text"))


def main():
    source, lock = load(os.path.join(I18N, "en.json")), load(LOCK)
    texts = {lang: load(os.path.join(I18N, lang + ".json")) for lang in LANGUAGES}
    changed = {k for k in source if lock.get(k) != source[k]}
    wanted = {lang: [k for k in source if k in changed or k not in texts[lang]] for lang in LANGUAGES}
    wanted = {lang: keys for lang, keys in wanted.items() if keys}
    for lang, keys in wanted.items():
        print("%s: %d to translate (%s)" % (lang, len(keys), ", ".join(keys)))
    if "--check" in sys.argv:
        sys.exit(1 if wanted else 0)

    if wanted:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("ANTHROPIC_API_KEY is not set, the texts above cannot be translated.")
        done = translate(source, texts, wanted)
        for lang, keys in wanted.items():
            for k in keys:
                if placeholders(done[lang][k]) != placeholders(source[k]):
                    sys.exit("%s %s: placeholders differ from the English text: %r" % (lang, k, done[lang][k]))
                texts[lang][k] = done[lang][k]
    for lang in LANGUAGES:  # in the order of en.json, without texts that are gone
        save(os.path.join(I18N, lang + ".json"), {k: texts[lang][k] for k in source})
    save(LOCK, source)
    print("translations are up to date")


if __name__ == "__main__":
    main()
