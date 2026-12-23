# Image Matcher

Find where a picture came from in a large pile of pictures, even when all you
have is a tiny, blurry, cropped copy, such as a screenshot of a round profile
avatar.

Image Matcher compares one picture with hundreds or thousands of others and
shortlists the few that most likely contain it. With the default settings you
look at 20 times fewer pictures.

![The Image Matcher window after a search: the target on the left, the ranked shortlist on the right](docs/screenshot.png)

*The pictures in this screenshot are generated test images.*

## What it does

- **Finds the same photo, even when it has changed a lot.** It still finds a copy
  that is very small, blurred, cropped, zoomed in, recompressed or colour-filtered.
- **Ranks instead of guessing.** Every picture gets a score, and the best few
  percent are copied into a shortlist folder, best first.
- **Reads pictures from a folder or a CSV list**, from [the internet](#searching-the-internet),
  or from an [Instagram profile's followers list](#searching-an-instagram-profiles-followers).
- **Desktop window or command line.** The window shows the picture being checked,
  progress and time left, and the shortlist as thumbnails.
- **Handles bad files.** Unreadable, corrupt or unsupported pictures are reported
  and skipped, so they never stop a search.

It compares pixels, not faces. It will not find a *different* photo of the same
person, and a high rank is not proof of who a picture shows.

## Installation

You need Windows 10 or 11 and [Python 3.14](https://www.python.org/downloads/)
(the version it was developed and tested on). Open PowerShell and run:

```powershell
git clone https://github.com/Skilipa/image-matcher.git
cd image-matcher
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Collecting from Instagram also needs Chrome. If Chrome is not installed, Selenium
downloads a copy the first time.

Other operating systems have not been tested. The program itself should run
there with `python gui.py`, but the `.bat` launcher is Windows only.

## Using the window

Double-click **`Start Image Matcher.bat`**, or run `.\.venv\Scripts\python.exe gui.py`.

1. **Picture to find:** the picture you are looking for, for example a screenshot
   of an avatar.
2. **Local pictures:** a folder of pictures (subfolders included), or a CSV list
   (see [CSV format](#csv-format)). Leave it empty when using an internet search or a
   profile link.
3. **Save results in:** where each search gets its own folder.
4. **Keep the best:** the share of pictures to shortlist. 5% means 20 times fewer
   pictures to look at, 10% means 10 times fewer.
5. Press **Start**. **Stop** ends early and still ranks what was checked.

When it finishes, the shortlist shows thumbnails, best first. Double-click one to
open it. Pictures marked **✓ likely match** passed at least one of the matching
thresholds. The **Log** tab shows every step and every skipped file.

The **Advanced** settings limit how many pictures are checked, choose how many
processor cores are used, and change the thresholds for a likely match. The defaults work for most searches.

### Searching the internet

Fill in **Internet search** with one of these, then press **Start**:

- **Words**, such as `Eiffel Tower`. Matching pictures are downloaded from Wikipedia,
  Wikimedia Commons and Openverse, a search engine for openly licensed pictures. No
  account is needed. It takes 100 pictures unless "Check at most" says otherwise.
- **A website address**, such as `example.com/gallery`. The pictures on that one page
  are downloaded. Links to other pages are not followed, and pictures that a page
  loads with scripts, or shows only after a login, are not found.

The downloaded pictures are then ranked like any others, so the words have to
describe what the picture shows. This does not search the whole internet for a picture.

Pictures from the internet belong to their authors. Point at a result to see the page
it came from, and check its licence there before using it.

### Searching an Instagram profile's followers

1. Enter a **Profile link** such as `https://www.instagram.com/username/` and press
   **Start**.
2. A Chrome window opens. **Log in to Instagram there yourself.** The program waits
   up to 5 minutes, including any code Instagram sends you.
3. The program opens the followers list, scrolls through it, downloads the
   pictures and compares them.

With **Stay logged in** ticked, you only log in the first time. The login is kept
in `.image_matcher\browser` in your user folder, separate from your own browser.
**Forget login** deletes it. Anyone using your Windows account could use a saved
login, so remove it on a shared computer.

The program does not get around logins, CAPTCHAs, private profiles or Instagram's
limits. When the list stops loading, it continues with the people it has read,
and the log compares that number with the total shown on the profile. For other
people's large accounts, Instagram usually shows only part of the list.

> **Read before using this feature.** Instagram's terms forbid automated
> collection without its permission, including on public profiles, and the
> account you log in with can be restricted. Use it only on profiles whose owner
> agrees, keep "Check at most" low, and stop if Instagram shows a warning. The
> collected pictures and usernames belong to other people: delete them when you
> are done.

## Using the command line

The command line searches local pictures or the internet, not Instagram.

```powershell
.\.venv\Scripts\python.exe main.py TARGET CANDIDATES [options]
```

For example, to shortlist the best 10% of a folder:

```powershell
.\.venv\Scripts\python.exe main.py avatar.png C:\pictures --keep 10
```

To search the internet, use `--web` with words or an address instead of the folder:

```powershell
.\.venv\Scripts\python.exe main.py photo.png --web "Eiffel Tower"
```

| Option | Meaning | Default |
|---|---|---|
| `--web TEXT` | Search the internet instead of a folder | off |
| `-o`, `--output FOLDER` | Where the search folder is created | `results` |
| `-k`, `--keep PERCENT` | Share of pictures to shortlist | 5 |
| `--limit N` | Check only the first N pictures | all |
| `--workers N` | Pictures compared at the same time | processor cores, at most 8 |
| `--alignment-min-score X` | Alignment score for a likely match, 0 to 1 | 0.72 |
| `--phash-max-distance N` | pHash distance for a likely match, 0 to 64 | 10 |
| `--orb-min-good-matches N` | ORB matches for a likely match | 12 |
| `-v`, `--verbose` | Show every step in the console | off |

Ctrl+C stops early and still ranks what was checked.

### CSV format

A CSV list gives each picture a name. Relative paths start at the CSV's folder.

```csv
username,image_path
first_user,pictures/first_user.jpg
second_user,C:/other/second_user.png
```

Rows with a missing value or a repeated username are reported and skipped.

### What a search saves

| File | Contents |
|---|---|
| `shortlist\` | Copies of the best pictures, named by rank |
| `ranked.csv` | Every picture, best first: name, page it came from, scores |
| `results.jsonl` | Raw results, written as the search goes, including failures |
| `run.log` | Every step and problem |
| `pictures\` | Downloaded pictures (internet and profile searches only) |

## How it works

Every picture goes through the same steps:

1. **Load:** check the file size and pixel count, detect the real format from the
   content (JPEG, PNG, WebP, BMP or GIF), fix the rotation, convert to RGB.
2. **Alignment:** slide the smaller picture over the larger one at 14 sizes and
   keep the best pixel correlation. Broad shading is removed first, so a shared
   background or colour scheme alone does not score highly. This decides most
   rankings, and it is what finds tiny, blurry crops.
3. **pHash:** a perceptual hash that recognises resized or recompressed copies.
4. **ORB:** feature matching with a geometric check, which finds rotated and
   cropped copies.
5. **Rank:** likely matches first, then by alignment score.

The scores are raw measurements, not percentages or probabilities.

## Accuracy

These are measurements on test data, not guarantees for your pictures.

With **one real avatar**, a 52 × 51 pixel screenshot, searched among its original
photo and 600 face pictures recoloured to look like it, the original ranked
**first**. It scored 0.94; the next best scored 0.53.

**Simulated avatars**, 25 per row, were each searched among 400 face pictures.
Half of those shared the original's background, layout and colours:

| Avatar | Ranked first | In the top 5% |
|---|---|---|
| Normal, very blurry, loosely cropped, zoomed in or colour-filtered | 25 of 25 | 25 of 25 |
| Tilted 8 degrees | 21 of 25 | 25 of 25 |
| Extremely blurry (16 pixels wide) | 12 of 25 | 24 of 25 |
| Mirrored | 2 of 25 | 6 of 25 |

It compares several pictures at the same time, one per processor core and at most 8.
Measured with two cores, it checks about 45 large pictures (1080 x 1350) or 100 small
ones (320 x 320) per second.

## Limitations

- A different photo of the same person will not be found.
- Mirrored pictures are mostly missed.
- Large shared frames, logos or overlays can cause false likely matches.
- Blank pictures cannot be compared.
- Instagram changes its pages often, so follower collection may need updating.
- Only one real avatar has been tested; the other results above are simulated.

## For developers

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The 194 tests use generated images and a small local imitation of the websites, so
they never use the internet. The follower-collection tests run Chrome invisibly
and are skipped if Chrome cannot start.

| Folder | Contents |
|---|---|
| `src/image_matcher/image_processing/` | Loading and the three comparison methods |
| `src/image_matcher/data_collection/` | Folder and CSV reading, internet and Instagram collection, downloads |
| `src/image_matcher/engine.py` | Runs a search; shared by the window and the command line |
| `src/image_matcher/gui/` | The desktop window and its background worker |
| `tests/` | Automatic tests, plus `evaluate_thresholds.py` |
| `tools/` | Scripts that build a test set and measure accuracy |

To repeat the accuracy measurements with your own picture:

```powershell
.\.venv\Scripts\python.exe tools\download_sample_faces.py
.\.venv\Scripts\python.exe tools\make_decoys.py path\to\original.jpg
.\.venv\Scripts\python.exe tools\evaluate_search.py
```

The first script downloads 200 portraits from randomuser.me, which names no clear
licence for them. They stay in `sample_data\private`, which git ignores: do not
publish them.

## License

Released under the [MIT License](LICENSE).
