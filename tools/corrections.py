"""Where the dataset differs from the printed Madinah Mushaf, put right.

Every page of the dataset was compared, stroke by stroke, with the King Fahd Complex's own print
files of this Mushaf (25 Dec 2026, owner's request). Its words and letters are all right; these
six places in the page layout and four surah names are not. The fonts are not touched: only the
line a word sits on, the place of one ayah number, and the spelling of the names in the index.

Each correction states what the dataset must hold before it is applied. If the dataset is ever
changed, by a newer commit or by its own fix, the build stops here instead of moving a wrong word.
"""

# (page, line the glyphs leave, line they go to, glyphs that move, what they are). A word leaves the
# end of its line for the start of the next, or the start of its line for the end of the one before.
MOVED_WORDS = [
    (27, 14, 15, "\ufcc3", "2:181 fa-innama opens line 15"),
    (177, 11, 12, "\ufc93", "8:6 wa-hum opens line 12"),
    (254, 7, 6, "\ufc7f", "13:37 ba'da closes line 6; the ma after it opens line 7"),
    (400, 5, 6, "\ufc70", "29:33 wa-qalu opens line 6"),
    (443, 12, 13, "\ufcc2", "36:52 ar-Rahman opens line 13"),
]

# The number of 84:21 stood after its second word, at the end of line 13. In print it follows the
# ayah's last word and the sign of prostration, in the middle of line 14.
AYAH_NUMBER = (589, 13, 14, "\ufcc1", "84:21:7", "84:22:1")

# Surah names as the print writes them: hamza on Ibrahim and al-Insan, none on al-Infitar and
# al-Inshiqaq (their alef is a joining one).
SURAH_NAMES = {
    14: ("ابراهيم", "إبراهيم"),
    76: ("الانسان", "الإنسان"),
    82: ("الإنفطار", "الانفطار"),
    84: ("الإنشقاق", "الانشقاق"),
}


class CorrectionError(Exception):
    """The dataset is not what a correction expects."""


def _expect(ok, message):
    if not ok:
        raise CorrectionError(message)


def _words(pages, page, line):
    entry = pages[page - 1][line - 1]
    _expect(entry["type"] == "text" and entry["line"] == line, f"page {page} line {line} is not a line of text")
    return entry["words"]


def _glyphs(pages, page, line):
    return "".join(w["qpcV2"].replace(" ", "") for w in _words(pages, page, line))


def move_word(pages, page, source, target, glyphs, what):
    """Moves [glyphs] to the neighbouring line, keeping the order of reading."""
    _expect(abs(source - target) == 1, f"page {page}: {what}: the lines are not neighbours")
    down = target > source
    first, second = min(source, target), max(source, target)
    before = _glyphs(pages, page, first) + _glyphs(pages, page, second)
    words, goal = _words(pages, page, source), _words(pages, page, target)
    word = words[-1 if down else 0]
    if down:
        _expect(word["qpcV2"] == glyphs, f"page {page} line {source} does not end as expected ({what})")
        words.pop()
        goal.insert(0, word)
    else:
        _expect(word["qpcV2"].startswith(glyphs), f"page {page} line {source} does not begin as expected ({what})")
        rest = word["qpcV2"][len(glyphs):]
        goal.append({**word, "qpcV2": glyphs})
        # Two words may be one entry in the dataset: only the first of them moves.
        if rest:
            words[0] = {**word, "qpcV2": rest}
        else:
            words.pop(0)
    after = _glyphs(pages, page, first) + _glyphs(pages, page, second)
    _expect(after == before, f"page {page}: {what}: the order of reading changed")


def move_ayah_number(pages, page, source, target, glyph, location, before):
    """Moves an ayah's number from the end of [source] to just before the word [before]."""
    words, goal = _words(pages, page, source), _words(pages, page, target)
    _expect(words[-1]["qpcV2"] == glyph and words[-1]["location"] == location,
            f"page {page} line {source} does not end with the number at {location}")
    at = [i for i, w in enumerate(goal) if w["location"] == before]
    _expect(len(at) == 1 and at[0] > 0, f"page {page} line {target} does not hold {before} once, past its start")
    ayah = location.rsplit(":", 1)[0]
    _expect(goal[at[0] - 1]["location"].rsplit(":", 1)[0] == ayah, f"page {page}: {before} does not follow {ayah}")
    goal.insert(at[0], words.pop())


def apply(pages):
    """Corrects [pages] in place (lists of lines, page 1 first) and returns them."""
    for page, source, target, glyphs, what in MOVED_WORDS:
        move_word(pages, page, source, target, glyphs, what)
    move_ayah_number(pages, *AYAH_NUMBER)
    for lines in pages:
        for line in lines:
            if line["type"] != "text":
                continue
            _expect(line["words"], "a line was left empty")
            keys = [w["location"].rsplit(":", 1)[0] for w in line["words"]]
            _expect(line["verseRange"] == f"{keys[0]}-{keys[-1]}", f"verse range {line['verseRange']} is not {keys[0]}-{keys[-1]}")
    return pages


def surah_name(number, name):
    """The surah's Arabic name as printed, from the dataset's [name]."""
    if number not in SURAH_NAMES:
        return name
    wrong, right = SURAH_NAMES[number]
    _expect(name == wrong, f"surah {number} is named {name}, expected {wrong}")
    return right