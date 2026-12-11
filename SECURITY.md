# SECURITY.md

png2cube is a local command-line converter. It has no accounts, no API keys, and no network calls.

## Secrets

There are none. The script does not read environment tokens, config files with credentials, or the clipboard.

## What it does with files

- Reads PNG bytes you name (single file) or every `.png` in a directory you name (`-d`).
- Writes `.cube` text to the path you name. An existing file at that path is replaced with no prompt.
- Batch mode writes `stem.cube` either next to each PNG or under `-o/--output-directory`. The output name uses only the PNG file stem, so a crafted file name cannot walk out of the output directory.

## What this design does not protect against

- A huge or hostile PNG can use a lot of RAM and CPU during decode. Width and height are capped (`maximum_hald_image_edge_pixels`), and LUT size is capped (`maximum_lut_three_dimension_size`).
- `--title` is copied into the `.cube` header after quotes and newlines are stripped. It is not a code-execution path.
- Image decode bugs in the bundled PNG reader would run with your user account. Feed the tool HALD files you trust.

## Related

Live checks: [TESTING.md](TESTING.md)
Agent contract: [AGENTS.md](AGENTS.md)
