"""Finds the episodes ("Folgen") in a Spotify playlist of radio plays.

Radio plays are cut into tracks of a minute or three, so a playlist such as
"Peppa Wutz - alle Hörspiele" is a long row of parts: episode 1 part 1, episode 1
part 2, ..., episode 2 part 1. The track names are all there is to go by, and
publishers write them in a handful of ways:

  Die Ritterburg - Teil 1                              Peppa Wutz, Conni, Pumuckl, Yakari
  Kapitel 01: Der gestohlene Honig (Folge 152)         PAW Patrol, Leo Lausemaus
  Kapitel 01 - Hexen gibt es doch (Folge 001)          Bibi Blocksberg, Benjamin Blümchen
  001 - und der Super-Papagei - Teil 01                Die drei ???, TKKG, Fünf Freunde
  Folge 9: Der Wunschbrunnen (Teil 2)                  Feuerwehrmann Sam
  Kapitel 2 - Bobo besucht den Zoo [Band 1]            Bobo Siebenschläfer

Taking the part off a name leaves the episode, and neighbours with the same
episode are one Folge. Nothing here talks to Spotify or to a speaker.
"""
import random
import re

PART = r"(?:Teil|Kapitel|Part|Track|Abschnitt|Chapter)"
NUM = r"\d+(?:\.\d+)?"
# "Kapitel 01: ...", "Kapitel 10.2 & Kapitel 11.1 - ..."
LEADING = re.compile(r"^%s\s*%s(?:\s*(?:&|\+|und)\s*%s\s*%s)*\s*[:.\-–—]\s*(.+)$" % (PART, NUM, PART, NUM), re.I)
# "... - Teil 3", "... (Teil 3)", "..., Teil 3/12", "... - Intro"
TRAILING = re.compile(r"^(.+?)\s*(?:[-–—:,|]\s*|\(\s*)(?:%s\s*%s(?:\s*(?:/|von|of)\s*\d+)?|Intro|Outro)\s*\)?$"
                      % (PART, NUM), re.I)
# the episode's number: "(Folge 131)", "Folge 9: ...", "001 - ..."
NUMBER = (re.compile(r"\s*[(\[]\s*(?:Folge|Episode|Band)\s*(\d+)\s*[)\]]\s*$", re.I),
          re.compile(r"^(?:Folge|Episode|Band)\s*(\d+)\s*[:.\-–—]\s*", re.I),
          re.compile(r"^(\d{1,4})\s*[:.\-–—]\s+"))
JINGLE = re.compile(r"\b(?:intro|outro|titel(?:song|lied|melodie)|theme|lied|song)\b", re.I)
MODES = ("continue", "next", "random")


def episode(name):
    """(episode, number, title) of the track called name, or None when it is not a part of one."""
    name = " ".join(name.split())
    m = LEADING.match(name)
    key = m.group(1) if m else None
    m = TRAILING.match(key or name)
    if m:
        key = m.group(1)
    if not key:
        return None
    title, number = key, None
    for pattern in NUMBER:
        m = pattern.search(title)
        if m and len(title) > len(m.group(0)):
            number = number if number is not None else int(m.group(1))
            title = (title[:m.start()] + title[m.end():]).strip()
    return key.casefold(), number, title.lstrip(". ")


def detect(tracks):
    """The Folgen of a playlist, in its order, or [] when it is not made of them.

    tracks are dicts with "name" and, if known, "ms" (the length). A Folge is
    {"title", "number", "start", "end", "parts"}: it covers tracks[start:end],
    and start includes the jingle in front of it, if there is one.
    """
    found = []
    for i, track in enumerate(tracks):
        e = episode(track.get("name") or "")
        if not e:
            continue
        key, number, title = e
        last = found[-1] if found else None
        # Stories released together carry the same number: "Die Einladung (Folge 23)". The title song
        # may come up again in the middle of a Folge, where the cassette was turned over.
        if last and i - last["end"] < 2 and (last["key"] == key or number is not None and last["number"] == number):
            last.update(end=i + 1, parts=last["parts"] + 1)
        else:
            found.append({"key": key, "title": title, "number": number, "start": i, "end": i + 1, "parts": 1})
    # one stray track of another Folge does not cut a Folge in two
    for k in range(len(found) - 2, 0, -1):
        before, stray, after = found[k - 1:k + 2]
        if stray["parts"] == 1 and before["key"] == after["key"] and after["start"] - before["end"] < 3:
            before.update(end=after["end"], parts=before["parts"] + after["parts"])
            del found[k:k + 2]
    folgen = [f for f in found if f["parts"] > 1]
    # a few chaptered tracks in a playlist of songs do not make it a row of episodes
    if len(folgen) < 2 or 2 * sum(f["parts"] for f in folgen) < len(tracks):
        return []
    taken = {i for f in found for i in range(f["start"], f["end"])}
    for f in folgen:
        del f["key"]
        i = f["start"] - 1
        if i >= 0 and i not in taken:
            ms = tracks[i].get("ms")
            if ms < 150000 if ms else JINGLE.search(tracks[i].get("name") or ""):
                f["start"] = i
    return folgen


def remember(state, uri, ms=0):
    """Note in state (a dict kept per playlist) what is playing, so that the next press can go on from it."""
    state.update(uri=uri, ms=int(ms))
    return state


def start(folgen, uris, mode, state):
    """(index, ms): the track a press of the preset starts with, and how far into it.

    uris are the playlist's track addresses, state what remember() kept; the
    playlist may have changed since. "continue" goes on where it stopped, "next"
    plays the Folge after the one last heard, "random" one not heard lately.
    """
    at = uris.index(state["uri"]) if state.get("uri") in uris else -1
    if mode == "continue" or not folgen:
        return (at, state.get("ms", 0)) if at >= 0 else (0, 0)
    if mode == "next":
        later = [f for f in folgen if f["start"] > at]
        return (later[0] if later and at >= 0 else folgen[0])["start"], 0
    # every Folge comes up once before one is repeated
    heard = set(state.get("heard", [])) & set(uris)
    fresh = [f for f in folgen if uris[f["start"]] not in heard and not f["start"] <= at < f["end"]]
    if not fresh:
        heard = set()
        fresh = [f for f in folgen if not f["start"] <= at < f["end"]] or folgen
    pick = random.choice(fresh)
    state["heard"] = sorted(heard | {uris[pick["start"]]})
    return pick["start"], 0
