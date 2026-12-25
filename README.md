# Rattil Mushaf data

The Mushaf data the [Rattil](https://github.com/hbalbaa3-code) Khatma app downloads on first
launch: the Madinah Mushaf (Hafs 'an 'Asim) as 604 page fonts plus the line layout of every page.

| Release file | What it is |
|---|---|
| `mushaf-vN.zip` | `fonts/pNNN.ttf` (one QPC V2 font per page), `fonts/bsml.ttf` (basmala), `pages/NNN.json` (lines of each page), `manifest.json` |
| `mushaf-vN.json` | size, SHA-256 and file count of the zip; the app checks the download against it |
| `mushaf-vN.files.json` | every file's path, size, SHA-256 and place in the zip; the app updates from it |
| `quran-index.json` | surahs, juz' starts and the first surah of each page |

## Sources

- **Fonts:** QPC V2, by the King Fahd Glorious Quran Printing Complex. They are converted from
  WOFF2 to TTF without changes, so their copyright and terms stay in the files.
- **Page layout:** [Quran.com](https://quran.com)'s v2 layout, via the
  [zonetecde/mushaf-layout](https://github.com/zonetecde/mushaf-layout) dataset, pinned to one
  commit in `tools/fetch-dataset.sh`.
- **Corrections** (from v2): every page was compared stroke by stroke with the Complex's own print
  files of this Mushaf. The dataset's words and letters are all right; five words sat on the wrong
  one of two neighbouring lines (pages 27, 177, 254, 400 and 443), the number of 84:21 stood in the
  middle of its ayah (page 589), and four surah names were misspelled (14, 76, 82, 84).
  `tools/corrections.py` puts them right, and stops the build if the dataset is not as it expects.

## Checks

`tools/build_mushaf.py` stops the build unless the data has 604 pages, 6,236 verses, 15 lines a
page (8 on the two opening pages), all 30 juz' starting on their printed pages, and every glyph a
page uses present in that page's font. The zip is reproducible: the same data gives the same bytes.

## Updates

The first install downloads the whole zip. Later releases change only some files, so the app
fetches `mushaf-vN.files.json` (its SHA-256 is pinned in the app build, like the zip's), compares
every file with the one it has, and reads only the changed ones out of the new zip by byte range,
checking each against its hash. Nothing is used until the whole new set is verified, and the old
data keeps working until then.

- A saved font carries the time of the save in its header, so a rebuilt font is never byte-identical
  to the published one. `build_mushaf.py --previous-zip` therefore keeps the previous release's exact
  bytes for every font that did not change (same source file, recorded as `src` in the manifest; or
  the same tables apart from the two header fields every save rewrites). `tools/sources-v1.json`
  holds the source hashes of v1, made before the manifest recorded them.
- The workflow compares each new release with the one before and stops if more than 300 files would
  change (a mass change makes every reader download the Mushaf again). To allow one on purpose, put
  the version number in a file `MASS_CHANGE_OK`.
- Every push rebuilds the published version and checks it comes out file for file as published.
- GitHub answers bursts of requests with 429 and `Retry-After`: ranges are batched (gaps up to 512 KB,
  at most 16 MB a request), so the whole Mushaf is about eight requests.
- `python tools/test_tools.py` runs the tools' tests.

## Publishing

`VERSION` holds the data version. Pushing to `main` builds and publishes release `mushaf-v<VERSION>`
if it doesn't exist yet. A published version is never replaced; bump `VERSION` to ship new data. The
run's summary lists the three pins (`rattil.mushafData`, `rattil.mushafSha256`,
`rattil.mushafFilesSha256`) to put in the app's `gradle.properties`.
