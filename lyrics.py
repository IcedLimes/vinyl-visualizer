"""Timed lyrics for the playing song, from LRCLib (lrclib.net): a free, open
lyrics database that needs no account or key.

Only lyrics timed line by line are used, and only from an entry for the same
song: the same title and artist, and the same length when it's known. A
search by title alone finds covers, remixes and songs that merely share the
name, often in another language, so it's never used. Songs with no match show
no lyrics rather than wrong ones.
"""

import functools
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

API = "https://lrclib.net/api/"
USER_AGENT = "vinyl-visualizer (https://github.com/IcedLimes/vinyl-visualizer)"
LENGTH_SLACK = 3.0  # seconds an entry's length may differ from the track's

_STAMP = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")
_WORD_STAMP = re.compile(r"<\d+:\d+(?:[.:]\d+)?>")   # enhanced LRC: a time per word
_EXTRA = re.compile(r"\s*(\([^)]*\)|\[[^\]]*\]|\s-\s.*)")  # "(feat. X)", "[Live]", " - Remastered 2011"
_FIRST_ARTIST = re.compile(r"\s*(?:,|&|/|;|\bfeat\.?|\bft\.?|\bx\b|\band\b)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class Line:
    time: float   # seconds into the track
    text: str     # "" for an instrumental break


def find(title, artist, album="", length=0.0):
    """The song's timed lyrics, as a tuple of Lines; () when there are none.
    Blocks on the network: call it from a worker thread. Raises OSError when
    LRCLib can't be reached, so a later try can still find them."""
    return _find(title.strip(), artist.strip(), album.strip(), round(length))


@functools.lru_cache(maxsize=32)  # skipping back and forth asks only once
def _find(title, artist, album, length):
    if not title or not artist:
        return ()
    if album and length:  # LRCLib's exact lookup needs all four
        hit = _request("get", track_name=title, artist_name=artist, album_name=album,
                       duration=length)
        if hit and _same_song(hit, title, length):
            return parse(hit["syncedLyrics"])
    titles = list(dict.fromkeys([title, _bare(title)]))
    first = _FIRST_ARTIST.split(artist)[0].strip()
    for who in dict.fromkeys([artist, first]):
        for name in titles:
            for hit in _request("search", track_name=name, artist_name=who) or ():
                if _same_song(hit, title, length):
                    return parse(hit["syncedLyrics"])
    return ()


def parse(lrc):
    """LRC text ("[01:02.50]words") → Lines in time order."""
    lines = []
    for raw in lrc.splitlines():
        stamps = _STAMP.findall(raw)
        if not stamps:  # [ar:...] tags and stray text
            continue
        text = _WORD_STAMP.sub("", _STAMP.sub("", raw)).strip()
        for minutes, seconds in stamps:  # a repeated chorus can carry several
            lines.append(Line(int(minutes) * 60 + float(seconds.replace(":", ".")), text))
    lines.sort(key=lambda line: line.time)
    return tuple(lines)


def _same_song(hit, title, length):
    if not isinstance(hit, dict) or not hit.get("syncedLyrics") or hit.get("instrumental"):
        return False
    if length and hit.get("duration") and abs(hit["duration"] - length) > LENGTH_SLACK:
        return False
    return _key(hit.get("trackName") or "") == _key(title)


def _bare(title):
    """The title without "(feat. X)", "[Live]" or " - Remastered 2011"."""
    return _EXTRA.sub("", title).strip() or title


def _key(title):
    """A title reduced to letters and digits, for comparing two spellings."""
    return "".join(c for c in _bare(title).casefold().replace("’", "'") if c.isalnum())


def _request(path, **params):
    url = API + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no such entry
            return None
        raise
