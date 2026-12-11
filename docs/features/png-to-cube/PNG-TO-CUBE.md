# PNG-TO-CUBE

Convert a HALD PNG color lookup table into an Adobe-style `.cube` file.

Pointers: [AGENTS.md](../../../AGENTS.md), [TESTING.md](../../../TESTING.md), [SECURITY.md](../../../SECURITY.md).

## Locked decisions

| Decision | Choice |
|---|---|
| Input layout | HALD only (pixel count is a perfect cube). ReShade unwrapped strips are out of scope. |
| Bit depth | 8-bit and 16-bit non-interlaced RGB/RGBA PNG, decoded in-process. Pillow is not used because it reduces 16-bit RGB to 8-bit. |
| Output | `.cube` with `LUT_3D_SIZE`, domain 0..1, 8 decimal places |
| Resize | `--size` / `-s` downsamples with trilinear interpolation. No upscale. |
| Batch | `-d` / `--directory` converts `.png` files in that folder only (not recursive). `-o` / `--output-directory` is optional. |
| Title | Optional `--title`. Default is the input PNG stem. Batch always uses each PNG stem. `--title` is ignored in directory mode. |
| Dependencies | Python 3 + NumPy |
| License | MIT |

## What shipped

- `png2cube.py` — convert, 16-bit load, `--size`, `-d/--directory`, `-o/--output-directory`
- `PictureFX_Chocolate.png` — sample 512×512 16-bit HALD
- `README.md`, `AGENTS.md`, `TESTING.md`, `SECURITY.md`, `LICENSE`, `requirements.txt`

## Live-pass session notes

See `TESTING.md` boxes for the pass that added 16-bit, resize, and batch.
