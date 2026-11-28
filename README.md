# zotdocx

[![tests](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml/badge.svg)](https://github.com/HbS66-pro/zotdocx/actions/workflows/tests.yml)

**English** | [中文](README.zh-CN.md)

`zotdocx` is a command-line tool that inspects and repairs Zotero citation fields directly inside Word (`.docx`) files. It only modifies the target `.docx`, never writes to your Zotero database, and preserves your existing document layout.

Every write command runs as a dry run by default. Pass `--apply` to write changes; the original file is backed up automatically before overwriting.

## Problems it solves

- **Plain-text citations left behind by AI drafting or rewriting**  
  When drafting, polishing, or expanding a paper with AI tools, in-text citations such as `[1]`, `[2,3]`, and `[4-6]` come out as plain text rather than live Zotero fields, forcing tedious manual re-insertion in Word. As long as the referenced items exist in your local Zotero library and the manuscript includes a reference list, `zotdocx lift` matches entries against `zotero.sqlite` and synthesizes valid superscript Zotero fields from scratch — even when the document contains zero existing Zotero fields.
- **Out-of-sync plain-text numbers in tables, captions, and notes**  
  In numeric citation styles (GB/T 7714, IEEE, Nature, Vancouver), reordering body citations leaves plain-text `[12]` references inside tables, figure/table captions, and notes stuck on old numbers. `zotdocx renumber` reorders body citations by first appearance and updates those plain-text numbers in sync without turning them into fields.
- **Split citation fields and stored/displayed number mismatches**  
  Heavy editing in Word can pull a Zotero field's end marker across paragraph boundaries or leave its stored JSON number out of sync with the displayed text. `zotdocx heal` pulls split field ends back into the original paragraph and aligns stored numbers with what is shown.
- **Broken links after deleting or re-importing library items**  
  Removing or re-importing items in Zotero leaves existing citations pointing to stale IDs. `zotdocx repair` relinks them against `zotero.sqlite` by item key or exact title.
- **Repeated "Cannot delete range" errors on Zotero refresh**  
  On some Windows + Word setups, Zotero's RTF insertion path triggers "Cannot delete range" on every refresh. `zotdocx patch` applies a plain-text write workaround to Zotero's `omni.ja`, paired with an optional Word macro that restores superscript formatting.

## Installation and common workflows

Requires Python 3.9+ (`lxml` is the only dependency):

```bash
pip install zotdocx
```

### Workflow 1: Convert plain-text citations in an AI-drafted manuscript into live Zotero fields

```bash
# 1. Dry run and inspect which Zotero item each reference matched (no file writes)
zotdocx lift paper.docx --show-text

# 2. Apply changes (creates a .bak backup; unmatched or ambiguous entries are skipped and reported)
zotdocx lift paper.docx --apply
```

Open the updated `.docx` in Word and click Zotero **Refresh** once so Zotero takes over the new fields (Word will prompt for a citation style on a fresh document). If you want a live bibliography, run **Add/Edit Bibliography** and remove the old plain-text reference list manually.

### Workflow 2: Clean up a numbered manuscript with existing Zotero fields

```bash
zotdocx status paper.docx            # Read-only audit: fields, numbering, superscript, broken links
zotdocx heal paper.docx --apply      # Repair cross-paragraph fields and internal number mismatches
zotdocx renumber paper.docx --apply  # Reorder by first appearance and sync table/caption/note numbers
```

To try the tool without touching a real manuscript, run `zotdocx demo` to generate a synthetic `demo.docx` and preview `status` and `renumber`.

## Commands

All modifying commands accept `--apply` (in-place write with an automatic `*.bak_<timestamp>` backup) and `--out <path>` (write to a separate file).

| Command | Purpose | Reads `zotero.sqlite` |
|---|---|---|
| `demo` | Generate a synthetic `demo.docx` (no real data) and run `status` + dry-run `renumber` | No |
| `status` | Report field structure, cross-paragraph splits, numbering mismatches, superscript coverage, plain-text distribution, and broken links (`--json`, `--show-text`) | Optional (for broken links) |
| `heal` | Pull cross-paragraph field ends back into the right paragraph and sync stored vs. displayed numbers | No |
| `renumber` | Reorder numeric citations by first appearance and sync plain-text digits in tables, captions, and notes (`--skip-note` leaves notes untouched) | No |
| `lift` | Convert plain-text body citations into superscript Zotero fields, reusing existing single-item fields or synthesizing new ones from the library (`--no-lib`, `--show-text`) | Optional (needed for synthesis) |
| `repair` | Relink broken citations by item key or exact title | Yes |
| `patch` | Inspect or apply the `omni.ja` workaround for "Cannot delete range" (`--auto` patches automatically) | No |

## How it works and boundaries

### File and data safety

- **Minimal archive edits**: Only `word/document.xml` is replaced; every other entry in the `.docx` archive is copied byte for byte. Output XML and zip integrity are validated before writing.
- **Read-only library access**: `lift`, `repair`, and `status` copy `zotero.sqlite` to a temporary file, open it read-only, and remove the temporary copy immediately afterward. Lookup order: `--zotero-db <path>` → `ZOTERO_DB` environment variable → `~/Zotero/zotero.sqlite`.
- **Privacy by default**: Standard terminal output prints IDs, counts, and status only, omitting manuscript text and item titles unless `--show-text` is explicitly passed.
- **Scripting support**: `status --json` emits pure JSON; exit codes are `0` (clean), `1` (issues detected), and `2` (usage or file error).

### Matching rules and known limitations

- **Strict matching, no guesswork**:
  - When synthesizing fields, `lift` excludes attachments, notes, annotations, and trashed items, matching the manuscript's reference list strictly by **DOI → normalized title containment → year and first-author disambiguation**. Missing, altered, or ambiguous entries are skipped and reported.
  - `lift` handles citations embedded inside full-sentence XML runs, citations split across adjacent text runs (e.g., `[` + `1` + `]`), and numeric ranges (`[1-3]`, `[1–3]`). Access dates (`[2026-05-17]`), tables, captions, notes, and the original reference list are never altered or deleted.
  - `repair` matches strictly by item key or exact title; ambiguous items are left untouched and reported.
- **Style coverage**: `status`, `heal`, and `repair` work with any CSL style. `renumber` and `lift` target numeric styles and recognize both Chinese and English labels (`图` / `表` / `注` / `参考文献`, `Figure` / `Table` / `Note` / `References`).
- **Platform**: Verified on Windows with Microsoft Word.

## Fixing "Cannot delete range" (Zotero integration patch)

If Zotero repeatedly throws **Cannot delete range** on refresh, close Zotero and Word and run in a terminal with write access to the Zotero folder:

```powershell
zotdocx patch --zotero-dir "C:\Program Files\Zotero" --auto --apply
```

`patch` backs up `omni.ja`, injects this repository's MIT-licensed snippet (`zotdocx/data/plaintext-fix.js`), and verifies the archive before replacing it. Zotero updates overwrite `omni.ja`, so re-run after upgrading. See [docs/integration-patch.md](docs/integration-patch.md) for details and manual steps.

Because the plain-text write path strips `\super`, body citation numbers render flat until restored. The companion Word macro in [docs/word-superscript.md](docs/word-superscript.md) restores and maintains superscript formatting automatically.

## Development and tests

```bash
pip install .
python tests/run_all.py
```

The test suite generates synthetic Chinese and English `.docx` files and SQLite fixtures on the fly; no real manuscripts or library data are stored in the repository. GitHub Actions runs the suite on Python 3.9, 3.11, and 3.13.

## License

MIT. See [LICENSE](LICENSE).
