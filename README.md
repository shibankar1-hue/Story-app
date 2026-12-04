# Kindle Pro Reading Kit

Make a black-and-white Kindle read EPUBs and PDFs as well as a dedicated pro
reader does. The kit has two parts:

| | What it does | Needs |
|---|---|---|
| **1. `kindlefix`** (this repo) | Fixes books **before** they go to the Kindle: faint/colored text, washed-out images, tiny PDF text, two-column PDFs, PDFs that should be EPUBs. | Any computer with Python. Works with every Kindle, no changes to the device. |
| **2. KOReader** ([guide](docs/KOREADER_GUIDE.md)) | Replaces/extends the Kindle's reading app with the most capable open-source e-ink reader: PDF reflow, contrast & font-weight control, dictionaries, highlight export, Calibre/OPDS libraries, reading stats, gestures. | A Kindle on a firmware that can be jailbroken. |

Use part 1 on any Kindle. Add part 2 if your firmware allows it.

---

## Why books look bad on a Kindle

* **Colored text becomes light grey.** Blue headings, links, grey "subtle" text and white-on-color boxes
  all turn into low-contrast grey on a 16-shade screen.
* **Transparent images turn into black boxes** and color photos lose contrast.
* **PDFs are fixed pages.** An A4/Letter page shrunk to 6–7" turns 11 pt text into ~6 pt; two-column
  papers are even worse, and thin fonts nearly vanish.

## What `kindlefix` does

```
kindlefix epub   book.epub     # high-contrast EPUB
kindlefix pdf    paper.pdf     # PDF re-laid-out for the Kindle screen
kindlefix reflow novel.pdf     # text PDF -> real EPUB (font size adjustable on the Kindle)
```

**`epub`**: makes all text black, removes background colors behind text, fixes thin fonts, text-shadow
and transparency, flattens transparent images onto white, makes pictures greyscale with better
contrast and shrinks them to the screen size (smaller files), stops wide images and tables from being
cut off, and adds the missing language tag that makes *Send to Kindle* reject a book.

**`pdf`**: crops the margins, **detects two-column layouts and splits them into reading order**, scales
the text to the full screen width, and cuts it into screen-sized pages **between lines** so text is
never sliced. It also darkens grey and thin text, sharpens, and keeps the table of contents. Text
usually ends up **1.5–2.5× bigger**.
* `--mode fit` keeps one page per page (for comics, slides, picture books)
* `--landscape` gives even larger text when you read with the Kindle turned sideways
* `--bold` thickens very thin fonts; `--gamma 2` darkens further
* Works on scanned PDFs too (it works on the page image)

**`reflow`**: converts a text-based PDF into a proper EPUB. It removes running headers, footers and
page numbers, joins lines into paragraphs (including across pages), repairs words hyphenated at line
ends, detects headings and builds chapters from the PDF outline. On the Kindle you can then choose
font, size and margins like any store-bought book. It doesn't work on scanned PDFs (pages that are
just pictures); use `pdf` for those.

![PDF before and after](docs/images/pdf-before-after.png)

*An A4 two-column page with 9 pt grey text becomes Kindle pages with large, black text in reading order.*

![EPUB before and after](docs/images/epub-before-after.png)

*EPUB: grey/blue text, a dark "tip" box and a transparent diagram, before (left) and after (right).*

## Quick start (no terminal)

1. Install Python from <https://www.python.org/downloads/> (on Windows, tick **"Add Python to PATH"**).
2. Double-click **Start Kindle Studio (Windows).bat** or **Start Kindle Studio (Mac).command**
   (on a Mac, the first time: right-click → Open).
3. Kindle Studio opens in your browser. Drop a book in, pick your Kindle, click Download.

## Install (one time, for the command line)

1. Install Python 3.9+ from <https://www.python.org/downloads/> (on Windows, tick **"Add Python to PATH"**).
2. Download this repository (green **Code** button → *Download ZIP*) and unzip it.
3. Open a terminal / Command Prompt in that folder and run:

   ```
   pip install .
   ```

## Use

```bash
kindlefix devices                          # list Kindle models
kindlefix epub "My Book.epub"              # -> My Book.kindle.epub
kindlefix pdf  "Paper.pdf" -d basic        # pick your model for a perfect fit
kindlefix pdf  "Comic.pdf" --mode fit
kindlefix pdf  "Textbook.pdf" --landscape --bold
kindlefix reflow "Novel.pdf"               # -> Novel.kindle.epub
kindlefix epub ~/Books -o ~/Books/kindle   # convert a whole folder
```

Pick your model with `-d`:

| `-d` | Model |
|---|---|
| `basic` | Kindle 2022 / 2024 (6", 300 ppi) |
| `basic-old` | Kindle 10th gen and older (6", 167 ppi) |
| `paperwhite` (default) | Paperwhite 2024 (7") |
| `paperwhite-11` | Paperwhite 2021 (6.8") |
| `paperwhite-old` | Paperwhite 2015–2018 (6") |
| `oasis` | Oasis (7") |
| `scribe` | Scribe (10.2") |

### Getting the files onto the Kindle

* **EPUB** → *Send to Kindle* (<https://www.amazon.com/sendtokindle>, the app, or e-mail to your
  `@kindle.com` address). Amazon converts it, and it syncs to all your devices.
* **PDF** → *Send to Kindle* as well, or USB cable: copy into the `documents` folder.
* **With KOReader** → copy EPUB/PDF directly over USB, or use Calibre's wireless connection.

### Which command for which book?

| Book | Best option |
|---|---|
| EPUB with grey/colored text or dark boxes | `kindlefix epub` |
| Novel / report as a text PDF | `kindlefix reflow` (best), else `kindlefix pdf` |
| Two-column paper, textbook | `kindlefix pdf` (try `--landscape`) |
| Scanned book | `kindlefix pdf --bold` |
| Comic, magazine, slides | `kindlefix pdf --mode fit` |

## Turning on the Kindle's own "pro" settings (no jailbreak)

These are built into recent Kindle firmware. Names vary slightly by model.

* **Aa → Font → Bold** slider: heavier text makes the biggest visible difference.
* **Aa → Layout**: margins, line spacing, and alignment (left-aligned avoids big gaps on small screens).
* **Aa → More → Reading Progress / Clock** and **Page Refresh** (on = cleaner, no ghosting).
* **Settings → Accessibility → Invert Black and White / Dark Mode** for night reading.
* **In PDFs: Aa → Contrast** (raise it) and rotate to **landscape** for wider pages.
* **Vocabulary Builder, Word Wise, X-Ray, highlights & notes** work on books sent with *Send to Kindle*.

## For developers

```bash
pip install -r requirements.txt
python -m unittest discover tests
python -m kindlefix --help
```

The code is in `kindlefix/`: `epub.py` (CSS/HTML/image fixes), `pdf.py` (cropping, column detection,
re-pagination), `reflow.py` (PDF → EPUB), `imaging.py` (e-ink image processing), `profiles.py`
(screen sizes).
