# png-2-cube-luts-python

Convert a **HALD PNG** color lookup table into an Adobe-style **`.cube`** file.

The converter is a single Python script. It reads 8-bit and 16-bit HALD PNGs, can shrink the 3D table with `--size`, and can convert a whole folder with `-d`.

| Doc | Role |
|---|---|
| [AGENTS.md](AGENTS.md) | How coding agents should work in this repo |
| [TESTING.md](TESTING.md) | Live-verify checklist |
| [SECURITY.md](SECURITY.md) | Threat model (no secrets, local files only) |
| [docs/features/png-to-cube/PNG-TO-CUBE.md](docs/features/png-to-cube/PNG-TO-CUBE.md) | Locked decisions |

## Requirements

- Python 3.7 or later
- [NumPy](https://numpy.org/)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## HALD sizes

A HALD PNG stores a 3D LUT as a 2D image. The pixel count must be a perfect cube. That cube root is `LUT_3D_SIZE`.

| HALD image | Native `LUT_3D_SIZE` |
|---|---|
| 512×512 | 64 |
| 1728×1728 | 144 |
| 4096×4096 | 256 |

This repo includes a 16-bit 512×512 sample: [`PictureFX_Chocolate.png`](PictureFX_Chocolate.png).

ReShade **unwrapped-cube** strips (wide images such as 1024×32) are not HALDs. This tool does not convert those.

## Usage

### One file

```bash
python3 png2cube.py input.png output.cube
python3 png2cube.py input.png output.cube --title "My Look"
python3 png2cube.py input.png output.cube --size 33 --title "My Look"
```

`--title` is optional. When you omit it, TITLE is the input PNG file name without the extension (so `Look.png` → `Look`), even if the `.cube` file has a different name.

`--size` / `-s` is the output `LUT_3D_SIZE` (for example `33` for many cameras and Resolve). It must be at least 2 and no larger than the PNG native size. Default: native size. Downsampling uses trilinear interpolation.

### A folder of PNG files

```bash
python3 png2cube.py -d ./hald_pngs
python3 png2cube.py -d ./hald_pngs -o ./cube_luts --size 33
```

`-d` / `--directory` converts every `.png` in that folder (not recursive). `-o` / `--output-directory` is optional; the default is to write each `.cube` next to its PNG. In batch mode the TITLE line is the PNG file name.

### Try the sample

```bash
python3 png2cube.py PictureFX_Chocolate.png PictureFX_Chocolate.cube
python3 png2cube.py PictureFX_Chocolate.png PictureFX_Chocolate_33.cube --size 33
```

The log line reports bit depth and sizes, for example:

```text
Wrote PictureFX_Chocolate.cube (LUT_3D_SIZE 64, 16-bit source, native 64)
```

## Notes

- Grade a **neutral identity HALD** in your editor. Keep the same pixel size. Use only color tools (no sharpen, blur, grain, or crop).
- 16-bit PNGs are stored at full 16-bit precision in the `.cube` (values 0.0–1.0, eight decimal places). Pillow is not used; it would reduce 16-bit RGB to 8-bit.
- A `.cube` file is plain text.

## License

[MIT](LICENSE). You may use, copy, modify, merge, publish, distribute, sublicense, and sell this software, as long as you keep the copyright notice and permission notice.

## Credits

The original png2cube idea, Windows zip, and the Chocolate sample HALD come from [Open Source Photography](https://opensource.photography) / PictureFX. This repository is a Python converter with 16-bit PNG loading, optional LUT resize, and directory batch mode.
