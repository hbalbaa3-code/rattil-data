"""Tests of the release tools: python3 tools/test_tools.py (CI runs it before every build)."""
import io
import json
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_mushaf  # noqa: E402
import corrections  # noqa: E402
import files_manifest as fm  # noqa: E402


def make_zip(path: Path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data, method in entries:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = method
            zf.writestr(info, data, compresslevel=9)


def make_font(modified: int, width: int = 500) -> bytes:
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "A"])
    fb.setupCharacterMap({65: "A"})
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((0, 500))
    pen.lineTo((500, 500))
    pen.closePath()
    glyph = pen.glyph()
    fb.setupGlyf({".notdef": glyph, "A": glyph})
    fb.setupHorizontalMetrics({".notdef": (width, 0), "A": (width, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "T", "styleName": "R"})
    fb.setupOS2()
    fb.setupPost()
    fb.font.recalcTimestamp = False
    fb.font["head"].modified = modified
    out = io.BytesIO()
    fb.font.save(out)
    return out.getvalue()


class FilesManifest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.index = self.tmp / "quran-index.json"
        self.index.write_bytes(b'{"pages":604}')

    def zip(self, name, entries):
        path = self.tmp / name
        make_zip(path, entries)
        return path

    def test_every_entry_reads_back_from_its_offset(self):
        entries = [
            ("fonts/p001.ttf", bytes(range(256)) * 40, zipfile.ZIP_DEFLATED),
            ("pages/001.json", b'{"lines":[]}', zipfile.ZIP_DEFLATED),
            ("fonts/bsml.ttf", b"stored bytes", zipfile.ZIP_STORED),
            ("manifest.json", b"{}", zipfile.ZIP_DEFLATED),
        ]
        z = self.zip("a.zip", entries)
        m = json.loads(fm.build(z, 7, self.index))
        self.assertEqual(m["format"], 1)
        self.assertEqual(m["version"], 7)
        self.assertEqual([f["path"] for f in m["files"]], ["fonts/bsml.ttf", "fonts/p001.ttf", "pages/001.json"])
        self.assertEqual(m["total"], sum(f["size"] for f in m["files"]))
        blob = z.read_bytes()
        self.assertEqual(m["zip"]["size"], len(blob))
        self.assertEqual(m["zip"]["sha256"], fm.sha256(blob))
        self.assertEqual(m["index"]["sha256"], fm.sha256(b'{"pages":604}'))
        data = {n: d for n, d, _ in entries}
        for f in m["files"]:
            raw = blob[f["offset"]:f["offset"] + f["csize"]]
            got = raw if f["method"] == 0 else zlib.decompress(raw, -15)
            self.assertEqual(got, data[f["path"]])
            self.assertEqual(f["sha256"], fm.sha256(data[f["path"]]))

    def test_fonts_carry_their_source_hash_and_it_reads_back(self):
        z = self.zip("a.zip", [("fonts/p001.ttf", b"f", 8), ("pages/001.json", b"p", 8)])
        raw = fm.build(z, 2, self.index, {"fonts/p001.ttf": "ab" * 32})
        files = {f["path"]: f for f in json.loads(raw)["files"]}
        self.assertEqual(files["fonts/p001.ttf"]["src"], "ab" * 32)
        self.assertNotIn("src", files["pages/001.json"])
        path = self.tmp / "m.json"
        path.write_bytes(raw)
        import subprocess
        out = subprocess.run([sys.executable, "-I", str(Path(fm.__file__)), "sources", str(path)],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), {"fonts": {"fonts/p001.ttf": "ab" * 32}})

    def test_same_zip_gives_the_same_manifest(self):
        z = self.zip("a.zip", [("fonts/p001.ttf", b"x" * 1000, zipfile.ZIP_DEFLATED)])
        self.assertEqual(fm.build(z, 1, self.index), fm.build(z, 1, self.index))

    def test_unsafe_names_are_refused(self):
        for bad in ("../evil.ttf", "/abs.ttf", "fonts/../x.ttf", "fonts\\p001.ttf", "noextension", "a b.ttf"):
            z = self.zip("bad.zip", [(bad, b"x", zipfile.ZIP_STORED)])
            with self.assertRaises(SystemExit, msg=bad):
                fm.build(z, 1, self.index)

    def test_compare_tells_what_differs(self):
        a = self.zip("a.zip", [("pages/001.json", b"1", 8), ("pages/002.json", b"2", 8), ("pages/003.json", b"3", 8)])
        b = self.zip("b.zip", [("pages/001.json", b"1", 8), ("pages/002.json", b"two", 8), ("pages/004.json", b"4", 8)])
        added, removed, changed = fm.compare(a, b)
        self.assertEqual((added, removed, changed), (["pages/004.json"], ["pages/003.json"], ["pages/002.json"]))
        self.assertEqual(fm.compare(a, a), ([], [], []))

    def test_ranges_batch_neighbours_and_split_far_ones(self):
        def f(offset, csize):
            return {"offset": offset, "csize": csize}

        close = [f(0, 100), f(200, 100), f(400, 100)]
        self.assertEqual(len(fm.plan_ranges(close)), 1)
        far = [f(0, 100), f(100 + fm.MAX_GAP + 1, 100)]
        self.assertEqual(len(fm.plan_ranges(far)), 2)
        long_run = [f(i * 1_000_000, 1_000_000) for i in range(40)]  # 40 MB, no gaps
        groups = fm.plan_ranges(long_run)
        self.assertGreater(len(groups), 1)
        for g in groups:
            self.assertLessEqual(g[-1]["offset"] + g[-1]["csize"] - g[0]["offset"], fm.MAX_SPAN)
        self.assertEqual(sum(len(g) for g in groups), 40)
        self.assertEqual(fm.plan_ranges([]), [])


class CarryForward(unittest.TestCase):
    def test_a_font_saved_at_another_time_is_the_same_font(self):
        old, new = make_font(modified=1000), make_font(modified=2000)
        self.assertNotEqual(old, new)
        kept, same = build_mushaf.carry_forward(old, new)
        self.assertTrue(same)
        self.assertEqual(kept, old)

    def test_a_changed_glyph_table_is_a_new_font(self):
        old, new = make_font(modified=1000, width=500), make_font(modified=2000, width=600)
        kept, same = build_mushaf.carry_forward(old, new)
        self.assertFalse(same)
        self.assertEqual(kept, new)

    def test_no_previous_font_means_new(self):
        new = make_font(modified=1)
        self.assertEqual(build_mushaf.carry_forward(None, new), (new, False))

    def test_same_source_keeps_the_published_bytes_even_if_the_tables_differ(self):
        old, new = make_font(modified=1, width=500), make_font(modified=2, width=600)
        self.assertEqual(build_mushaf.carry_forward(old, new, src="aa", old_src="aa"), (old, True))

    def test_another_source_with_other_tables_is_new(self):
        old, new = make_font(modified=1, width=500), make_font(modified=2, width=600)
        self.assertEqual(build_mushaf.carry_forward(old, new, src="bb", old_src="aa"), (new, False))

    def test_stripping_hints_is_part_of_the_source(self):
        d = Path(tempfile.mkdtemp()) / "f.woff2"
        d.write_bytes(b"font")
        self.assertNotEqual(build_mushaf.source_hash(d, False), build_mushaf.source_hash(d, True))

    def test_identical_bytes_are_reused(self):
        f = make_font(modified=5)
        self.assertEqual(build_mushaf.carry_forward(f, f), (f, True))


def word(glyphs, location):
    return {"qpcV2": glyphs, "location": location}


def text(line, *words):
    keys = [w["location"].rsplit(":", 1)[0] for w in words]
    return {"line": line, "type": "text", "words": list(words), "verseRange": f"{keys[0]}-{keys[-1]}"}


class Corrections(unittest.TestCase):
    def glyphs(self, pages, line):
        return [w["qpcV2"] for w in pages[0][line - 1]["words"]]

    def test_a_word_goes_down_to_open_the_next_line(self):
        pages = [[text(1, word("a", "2:1:1"), word("b", "2:1:2")), text(2, word("c", "2:1:3"))]]
        corrections.move_word(pages, 1, 1, 2, "b", "b opens line 2")
        self.assertEqual((self.glyphs(pages, 1), self.glyphs(pages, 2)), (["a"], ["b", "c"]))

    def test_a_word_goes_up_alone_when_its_entry_holds_two(self):
        pages = [[text(1, word("a", "2:1:1")), text(2, word("bc", "2:1:2"), word("d", "2:1:3"))]]
        corrections.move_word(pages, 1, 2, 1, "b", "b closes line 1")
        self.assertEqual((self.glyphs(pages, 1), self.glyphs(pages, 2)), (["a", "b"], ["c", "d"]))

    def test_another_word_there_stops_the_build(self):
        pages = [[text(1, word("a", "2:1:1"), word("x", "2:1:2")), text(2, word("c", "2:1:3"))]]
        with self.assertRaises(corrections.CorrectionError):
            corrections.move_word(pages, 1, 1, 2, "b", "b opens line 2")

    def test_the_ayah_number_follows_its_last_word(self):
        pages = [[text(1, word("a", "84:21:1"), word("n", "84:21:7")),
                  text(2, word("b", "84:21:6"), word("c", "84:22:1"))]]
        corrections.move_ayah_number(pages, 1, 1, 2, "n", "84:21:7", "84:22:1")
        self.assertEqual((self.glyphs(pages, 1), self.glyphs(pages, 2)), (["a"], ["b", "n", "c"]))
        # Done once only: a dataset that already has it right is not touched, the build stops.
        with self.assertRaises(corrections.CorrectionError):
            corrections.move_ayah_number(pages, 1, 1, 2, "n", "84:21:7", "84:22:1")

    def test_names_are_corrected_only_from_the_spelling_known(self):
        self.assertEqual(corrections.surah_name(14, "ابراهيم"), "إبراهيم")
        self.assertEqual(corrections.surah_name(2, "البقرة"), "البقرة")
        with self.assertRaises(corrections.CorrectionError):
            corrections.surah_name(84, "الانشقاق")


if __name__ == "__main__":
    unittest.main(verbosity=2)
