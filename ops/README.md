# Deploying the site

The site is built on this machine and uploaded to the server as a numbered release. The server never
runs git or Hugo. Every server command is appended to `ops/ssh-log.md`, which git ignores.

```sh
ops/deploy.sh                  # build, upload, switch, health check; switches back by itself if unhealthy
ops/deploy.sh --dry-run        # build and print what would happen on the server (no ssh)
ops/deploy.sh --status         # what is live, which releases exist, health check
ops/deploy.sh --rollback       # switch to the release before the live one
ops/deploy.sh --rollback <id>  # switch to a named release (ids: `--status`)
ops/update.sh                  # report newer Hugo / PaperMod upstream, build, git diff --stat
ops/update.sh --theme          # also overwrite themes/PaperMod with upstream
```

- Hugo is pinned in `ops/hugo-version` (0.170.1; the server has no Hugo since 2026-12-09, everything is built here). `deploy.sh` refuses another local
  version unless you pass `--any-hugo`. Install it with the release tarball from
  https://github.com/gohugoio/hugo/releases into `~/.local/bin`.
- The handwriting step runs with `uv run --locked`, so uv must be installed and `uv.lock` must match
  `pyproject.toml` (run `uv lock` after editing dependencies by hand).
- A dirty working tree deploys with a warning and a `-dirty` suffix in the release id.
- Releases are `/srv/personal-site/releases/<YYYYmmdd-HHMMSS>-<shortsha>[-dirty]/`; the newest 5 are kept.
  Unchanged files are hard-linked to the live release (`rsync --link-dest`), so only changes are uploaded.
- `current` is switched atomically (`ln -sfn` to a temp name, then `mv -T`).
- The health check runs on the server: `curl -fsS --resolve maxcl.co.uk:443:127.0.0.1 https://maxcl.co.uk/`
  and `/publications/`.
- Each release has a `REVISION` file (sha, dirty flag, date, build host, Hugo version). Caddy would serve it
  at https://maxcl.co.uk/REVISION. That is harmless (no secrets), but the Caddyfile below hides it anyway.

## Previewing handwriting

Handwriting mode is switched by `params.handwriting` in `config.yml`. With `false`, builds
(and so `ops/deploy.sh`) leave it out entirely: no switch, script, ink or markers. Set
`HUGO_PARAMS_HANDWRITING=true` or `false` to override it for one build, e.g.
`HUGO_PARAMS_HANDWRITING=true ops/deploy.sh`. The local preview below always has it on. The
templates check the setting through `layouts/_partials/handwriting-enabled.html`.


Everything here runs locally, with no deploy. Run these commands from the site directory with
Hugo and [uv](https://docs.astral.sh/uv/) available. The Python tools are a uv project:
`pyproject.toml` lists the dependencies (ReportLab, PyMuPDF) and `uv.lock` pins them. `uv run`
creates `.venv/` and installs them on first use, and `uv add` or `uv remove` changes them.
Local files go in `handwriting-worksheets/`, which git ignores except for `filled/`.

```sh
uv run ops/handwriting.py prepare    # hugo build into handwriting-worksheets/site, then annotate
uv run -m http.server 8321 --bind 127.0.0.1 --directory handwriting-worksheets/site
```

`prepare` replaces the previous preview build each time. It also writes
`handwriting-worksheets/catalog.json`, which lists the prompts that do not have ink yet. Open the
preview at http://127.0.0.1:8321/ and use the **Handwriting** switch in the top right. Run
`prepare` again after editing the site or importing ink. `worksheet` also runs it first. With a
directory argument (as `ops/deploy.sh` uses it), `prepare` builds for the real domain and writes
no catalog.

To try the browser side with simulated ink:

```sh
# The mock folder is outside blank/, so rm-sync leaves it alone.
uv run ops/handwriting.py worksheet handwriting-worksheets/mock/worksheet.pdf --page / --limit 12
uv run ops/handwriting.py mock-export handwriting-worksheets/mock/worksheet.json \
  handwriting-worksheets/mock/mock-export.json
uv run ops/handwriting.py import-mock handwriting-worksheets/mock/worksheet.json \
  handwriting-worksheets/mock/mock-export.json handwriting-worksheets/site/handwriting/ink.json
```

The demo ink lasts until the next `prepare`. `--page` takes the path of one page: `/` is the
homepage and `/notes/` is the notes list, not the notes themselves. Omit it to cover every page.
`--limit` caps the number of prompts. The PDF matches the reMarkable 2 display proportions and
size. `--letter-height-mm` (default 7) sets the capital rule at the top of each box, and
`--x-height-mm` (default 4) the dashed guide for small letters such as n and m. Small letters
reached 4 mm on the first worksheets. The space below the baseline is one x-height.

The importer does not rely on the guides alone. It measures where the small letters actually
sit on each worksheet: the body of the lowercase is the densest band of ink, and the band's
edges give the writing's own baseline and x-height. It measures along the centres of the
strokes (drawn thin, `MEASURE_STROKE_WIDTH`), so the pen width does not change the size: a
thicker pen gives thicker strokes on the site, not smaller writing. With fewer than 3 rows of writing, or an
implausible result, it uses the printed guides; older worksheet maps without the dashed guide
assume 0.4 of the capital height. The site sizes each word in CSS `ex`, so it follows the
x-height of whichever font the browser uses. Typed EB Garamond measured the same way has a band
1.10 ex tall (overshoot and serifs), so the writing's band is scaled to that.
`TYPE_BAND_EX` in `ops/handwriting_pdf.py` holds this value; re-measure it if the font
changes.

Add `?handwriting=debug` to a page URL to see each word's image box, the font's baseline,
x-height and capital height, and the worksheet's baseline, dashed line, capital rule and box
bottom as scaled.
`--text-height-mm` (default 7) sets the capital height of the typed prompt, and so how many
words go in each box. Lower it if you could fit more on a line. Each box fits one line. Wide
prompts continue in numbered boxes, and the JSON records each box in PDF points from the top
left of its page.

Preparation inserts inline markers into the built HTML. It derives each ID from the source
page, prompt text and repeat number. Copies of a news item share its IDs across views, while
separate occurrences receive their own IDs. Changing a prompt returns that passage to typed
display until matching ink is available. Homepage button labels are included. Long prose is split
at sentence and clause boundaries
where possible. Paragraphs containing code or math and text inside tables stay typed.

The mock export simulates word boxes and emits demo ink for the browser. `prepare` needs only
the Python standard library and Hugo.

### Importing a completed reMarkable worksheet

The completed worksheet exported from the reMarkable is the only file the import needs, so
it is the one to keep: `handwriting-worksheets/filled/` is in git, and the rest of
`handwriting-worksheets/` is not. After the writing pages, each worksheet has a page (more if
needed) holding the whole worksheet map (prompt IDs, text and fingerprints, box and guide
positions) as lines of small encoded text. Don't delete it on the reMarkable. The template lines are drawn only in the colours in `TEMPLATE_COLORS`
(`ops/worksheet_map.py`), which no pen produces. The reMarkable export keeps the original page,
text and colours included, and adds the pen strokes after it, so the importer reads the map from
the page text and takes every path in another colour as ink.

`worksheet` writes new worksheets to `handwriting-worksheets/blank/`. `src/sync.py handwriting`
in rm-sync (`~/scripts/rm-sync`, or wherever it is checked out) uploads each new blank PDF once
to the **Handwriting** folder on the reMarkable. After you write on a worksheet, the sync exports
it to `handwriting-worksheets/filled/` under the same file name, and again after each change. The
sync deletes nothing. Trash a finished worksheet on the reMarkable, and the sync will not upload
it again. If you change a blank after uploading it, save it under a new name.

```sh
uv run ops/handwriting.py worksheet --page /    # e.g. handwriting-worksheets/blank/2026-12-11-home.pdf
(cd ~/scripts/rm-sync && uv run src/sync.py handwriting)   # upload; run again after writing
uv run ops/handwriting.py import-pdf    # every filled worksheet; or name one, e.g. 2026-12-11-home
uv run ops/handwriting.py prepare    # rebuild the preview with the new ink
git add handwriting-worksheets/filled static/handwriting    # keep the exports with the ink
```

Without an output path, `worksheet` names the PDF after the date and `--page`. The name ends in
`home` for `/`, `notes` for `/notes/`, or `all` without `--page`. It adds `-2`, `-3`, and so on
rather than replace an existing worksheet. A JSON copy of the map goes beside the PDF, for
`mock-export` and `import-mock`; the import does not use it.

Without names, `import-pdf` imports every PDF in `filled/`, in name order (so oldest first), so
ink for a prompt redrawn on a later worksheet wins. It skips exports without a printed map:
worksheets made before 2026-12-11 had their map only in the JSON beside the blank. It
merges the ink into `static/handwriting/ink.json` (`--output` for another manifest). To import
one worksheet, name its PDF, or just its file name in `filled/`. The ink lives
in `static/`, not `data/` or `content/`, because the browser fetches the manifest and each word's
SVG as files. Hugo copies `static/` into the site unchanged. It reads `data/` only during the
build, and `content/` holds pages. Every build includes the ink, but nothing goes live until you
deploy. Check the preview, then commit the manifest and its `words/` SVGs, or discard them with
git. `ops/deploy.sh` ships uncommitted ink too, with its usual `-dirty` warning. Because the
catalog leaves out prompts that already have ink, the next worksheet covers only the remaining
prompts.

The importer uses the writing boxes and baselines from the printed map, and writes an SVG per
word next to the manifest. Every prompt with ink in at least one row is merged into the
manifest. Words in rows without usable ink, because the box was left empty or its words could
not be told apart (crossed out, say), have no image and stay typed on the site. A prompt with
some ink counts as done, so `prepare` does not put it on the next worksheet. When a prompt
already has ink, an import replaces only the words it has new ink for.

When a row's gaps are ambiguous (the importer says it "could not confidently split the ink"),
its words can be split by hand in `handwriting-worksheets/filled/word-breaks.json`, which is kept
in git with the exports. It maps worksheet name, then `<prompt id>:<first word index>` of the row,
to the x positions of the breaks between its words, in worksheet points:

```json
{"2026-12-11-home-2": {"8039d6c4f683fa82197e:10": [170.8, 214.0]}}
```

A break must fall in a gap, not through connected ink, and each word must keep some ink.

To redraw words you don't like, open the preview with `?handwriting=debug` and click them;
clicking again unmarks a word. Marks are kept across pages. **Copy command** in the debug key
copies `uv run ops/handwriting.py evict <prompt id>:<word> ...`. Run it in the site directory. The
words become typed text again (`evict` and `import-pdf` also update the local preview, so a reload
shows the change), and `handwriting-worksheets/filled/evicted.json` (in git) records
them under the worksheet their ink came from, so importing that worksheet again leaves them out.
Their prompts count as pending, so the next `worksheet` includes them, with the rows to rewrite
labelled `redraw`. Write at least those rows. Rows left empty keep their earlier ink, and the
new ink replaces the evicted words when you import it.

Writing over the edge of a box is fine. Each stroke goes to the box it overlaps most, or to the
nearest box within one capital height when it touches none, and the word keeps the overhanging
ink. On the site, each word image spans its ink, so a line grows only as far as its writing
reaches above or below the typed text. The importer reports strokes further from every
box, which it ignores, and rows whose word gaps are ambiguous. It uses the typed prompt to count
the expected words, so check that the writing appears under the right words in the preview. It needs a vector export (no raster images) with the page proportions of the original PDF.

## One-time server setup (as root on the server)

Run these in order. Nothing changes for visitors until the Caddy step, and that step serves the same files.

```sh
# 1. Directories
install -d -m 755 -o root -g root /srv/personal-site /srv/personal-site/releases

# 2. Seed the first release from what is live now, then point `current` at it
seed=20260101-000000-seed
cp -a /server/personal/www /srv/personal-site/releases/$seed
chown -R root:root /srv/personal-site/releases/$seed
find /srv/personal-site/releases/$seed -type d -exec chmod 755 {} +
find /srv/personal-site/releases/$seed -type f -exec chmod 644 {} +
ln -sfn releases/$seed /srv/personal-site/.current.tmp && mv -T /srv/personal-site/.current.tmp /srv/personal-site/current
ls -l /srv/personal-site/current
diff -r /server/personal/www /srv/personal-site/current && echo identical

# 3. Caddy: in the maxcl.co.uk site block, change the root and hide REVISION.
grep -n -B3 -A8 'server/personal/www' /etc/caddy/Caddyfile
```

In the Caddyfile, replace the `root * /server/personal/www` line (whatever it exactly says) with:

```caddy
	root * /srv/personal-site/current
	respond /REVISION 404
```

`respond` is evaluated before `file_server` only if it comes earlier in the directive order; Caddy orders
`respond` before `file_server` by default, so the two lines above work as they are. Then:

```sh
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
curl -fsS -o /dev/null -w '%{http_code}\n' https://maxcl.co.uk/       # 200
curl -s -o /dev/null -w '%{http_code}\n' https://maxcl.co.uk/REVISION  # 404
```

Requirements on the server: `rsync` (3.1 or newer, for `--chown`), `curl`, and root SSH access under the
name `hetzner` in `~/.ssh/config` on this machine. The old `/server/personal/personal-site` checkout and
`/server/personal/www` can stay as a fallback and be removed once a few deploys have worked. To undo the
Caddy change, put the old root line back and reload.

## Rolling back

`ops/deploy.sh --rollback` switches `current` to the previous release in one atomic step and health-checks it.
A failed deploy already switches back automatically. If Caddy itself is broken, on the server:
`ln -sfn releases/<id> /srv/personal-site/.current.tmp && mv -T /srv/personal-site/.current.tmp /srv/personal-site/current`.

## The old GitHub Pages workflow

`.github/workflows/hugo.yml` (Hugo 0.147.2, GitHub Pages) was removed. It never ran, there is no Pages site,
and it pins a different Hugo version from the one the site is built with.
