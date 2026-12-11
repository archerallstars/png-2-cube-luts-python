# TESTING.md

Live verification outline for png2cube. Check a box only after that feature ran in this environment. Unit tests are a gate, not a substitute.

## Gates

- [x] Script compiles (`python3 -m py_compile png2cube.py`)
- [x] `--help` prints single-file and `-d/--directory` usage

## Features

- [x] Single-file convert of a 512×512 HALD PNG writes `LUT_3D_SIZE 64` and 262144 data rows
- [x] 16-bit PNG samples are kept (first .cube RGB is not the 8-bit high-byte value)
- [x] `--size 33` writes `LUT_3D_SIZE 33` and 35937 data rows
- [x] `--size` larger than native size exits with an error
- [x] `-d/--directory` converts every `.png` in a folder into `.cube` files
- [x] `-o/--output-directory` writes those cubes into a separate folder
- [x] Tiny 16-bit identity HALD (8×8, native size 4) round-trips known sample values
- [x] Without `--title`, TITLE is the input PNG stem even when the output `.cube` name differs

## Not features

- ReShade / unwrapped-cube PNG layout
- Recursive directory walk
- Identity HALD generation
- Applying a LUT to a photograph
- Windows `.exe` packaging
