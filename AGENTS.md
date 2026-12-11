# AGENTS.md

Contract for coding agents working in this repository.

png-2-cube-luts-python is a local CLI that converts HALD PNG LUTs to Adobe `.cube` files. The runnable program is `png2cube.py`.

## Source of truth

- Live checks: [TESTING.md](TESTING.md). Do not copy the boxes here. Check or uncheck a box only after a live pass of that feature.
- Threat model: [SECURITY.md](SECURITY.md). Do not copy the full analysis here.
- Feature notes: [docs/features/png-to-cube/PNG-TO-CUBE.md](docs/features/png-to-cube/PNG-TO-CUBE.md)

## Coding standard

Follow the elementary-coder skill on every edit to `png2cube.py` and on every new script: descriptive names, function headers, a comment on every return, explicit `else` branches, file I/O through the queue, threads for independent files, `TESTING.md` / `SECURITY.md` / `docs/features/` kept in the same round.

## What this repo ships

- `png2cube.py` — converter
- `PictureFX_Chocolate.png` — sample 512×512 16-bit HALD
- `README.md`, `AGENTS.md`, `TESTING.md`, `SECURITY.md`, `LICENSE`, `requirements.txt`
- `docs/features/png-to-cube/` — locked decisions

Do not add the original Windows `.exe`, `png2cube-py-script.txt`, or the old zip README `.txt` files.

## Commands

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python3 -m py_compile png2cube.py
.venv/bin/python3 png2cube.py --help
.venv/bin/python3 png2cube.py PictureFX_Chocolate.png /tmp/sample.cube --size 33
```

## Scope

Stay on HALD PNG → `.cube` unless the user asks otherwise. Do not add ReShade unwrapped-cube layout, recursive directory walk, identity HALD generation, or “apply LUT to a photo” without an explicit request.

`--title` is optional. When it is omitted, TITLE is the input PNG stem (`Path(input_hald_png_path).stem`), not the output `.cube` stem.

Do not load RGB PNG with Pillow. Pillow reduces 16-bit RGB to 8-bit. The in-process PNG reader in `png2cube.py` is the path that keeps 16-bit samples.

When you change convert, resize, batch, or decode behavior, update `TESTING.md` boxes for the features you touched and run those live checks before you claim they work.
