# Instagram Image Matcher

Give it one picture (even a small, blurry avatar) and a pile of pictures. It ranks
the pile and copies the most similar few into a folder, so there are 10-20 times
fewer to look through.

It compares pixels, not faces. **A high rank is not proof of identity**, and a
*different* photo of the same person will not be found.

## Use the window

Double-click `Start Image Matcher.bat` (after the setup below), or run:

```powershell
.\.venv\Scripts\python.exe gui.py
```

Choose the picture to find, the folder of pictures to search and where to save the
results, then press Start. The window shows the picture being checked, a progress
bar, the time left and, at the end, the shortlist. Stop ranks what was finished.

### Searching a profile's followers

Enter a profile link and press Start. Chrome opens; log in there yourself. The
program waits up to 5 minutes, then opens the follower list, scrolls through it,
downloads the pictures into the run's `pictures` folder and compares them. "Check
at most" also limits how many followers are collected. With "Stay logged in"
ticked, you only log in the first time: the login is kept in
`.image_matcher\browser` in your user folder, separate from your own browser.
Anyone using your Windows account could use it, so press "Forget login" to delete it.

It does not get around logins, CAPTCHAs, private profiles or limits. If Instagram
stops loading the list, the program continues with what it has, so a result may
cover only some of the followers.

**Instagram's terms forbid automated collection without permission, including on
public profiles, so the account you log in with could be restricted.** The pictures
and usernames belong to other people: delete them when you are done.

## Use the command line

```powershell
.\.venv\Scripts\python.exe main.py TARGET CANDIDATES --keep 5
```

- `TARGET`: the picture to look for.
- `CANDIDATES`: a folder of pictures, or a CSV with the columns
  `username,image_path` (relative paths start at the CSV's folder).
- `--keep`: percentage to shortlist. 5 means 20x fewer, 10 means 10x fewer.

Ctrl+C stops early and ranks what was finished. Each run gets its own folder in
`results/`:

| File | Content |
|---|---|
| `shortlist/` | Copies of the best pictures, named by rank |
| `ranked.csv` | Every picture, best first, with username, profile link and measurements |
| `results.jsonl` | Raw results, saved as the run goes, including failures |
| `run.log` | Detailed log |

The command line searches local pictures only. `legacy/` holds earlier versions of
some files and is not used by the program.

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest
```

Developed and tested on Python 3.14.4 only. Python 3.11 is the oldest version the
code is written for, but neither 3.11 nor 3.12 has been tested, and the pinned
dependency versions may not all be available for them.

## How it works

1. **Load**: check limits, detect the real format, fix rotation, convert to RGB.
   An unreadable picture is reported and skipped.
2. **Alignment** (`alignment.py`): slide the small picture over the large one at
   many sizes and keep the best pixel correlation. Broad shading is removed, so
   similar colours alone do not score highly. This decides most rankings.
3. **pHash** and **ORB**: extra evidence for near-identical and rotated copies.
4. **Rank** (`engine.py`): potential matches first, then by alignment score.

Scores are raw measurements, not percentages or probabilities. Settings are in
`config.py`.

## Measured results

One real pair (a 52 px avatar and its 899x1599 original) among 600 decoys: the
original ranked first, scoring 0.94 against 0.53 for the next picture.

Simulated avatars, 25 per row, among 400 pictures. Half of the pictures share the
same background, layout and shading (`tools/evaluate_search.py`):

| Avatar | Ranked first | In top 5% | In top 10% |
|---|---|---|---|
| Normal, very blurry (26 px), loose screenshot, zoomed in, or colour filter | 25 | 25 | 25 |
| Tilted 8 degrees | 21 | 25 | 25 |
| Extreme blur (16 px) | 12 | 24 | 24 |
| Mirrored | 2 | 6 | 8 |

To rebuild the test set, run `tools/download_sample_faces.py`, then
`tools/make_decoys.py ORIGINAL`. `tests/evaluate_thresholds.py` checks the pHash
and ORB thresholds on computer-drawn images.

## Known limitations

- Follower collection has been tested against a local imitation of Instagram, not
  the real site. It may need changes when Instagram changes its pages.
- Only one real avatar has been tested; the rest are simulated.
- Mirrored pictures are mostly missed.
- In larger pictures, a shared frame, logo or overlay can cause false matches.
- Blank pictures cannot be compared.

## Not built yet

Resuming an interrupted run, and packaging as an .exe.
