# Copied from Unslop

These four files are copies of scripts from <https://github.com/theclaymethod/unslop>, taken at
commit `0f4a07f5ca8bb400b4d4450b00d67c6e4a30b85a` (version 2.3.0) and read on 12 December 2026.
The owner chose on that day to use Unslop's own scanner rather than a checker written here.

## Licence

Unslop's `README.md` and the frontmatter of its `SKILL.md` both state the licence as MIT. The
repository has no licence file and no copyright line, so the notice below is the standard MIT
text with the authors named as the project names them.

> MIT License. Copyright (c) the Unslop authors (github.com/theclaymethod/unslop).
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software
> and associated documentation files (the "Software"), to deal in the Software without
> restriction, including without limitation the rights to use, copy, modify, merge, publish,
> distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
> Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or
> substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING
> BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
> NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
> DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Part of Unslop's phrase catalogue draws on Wikipedia's "Signs of AI writing" page, which is
published under CC BY-SA.

## The files, and the SHA-256 of each original (`scripts/<name>` in Unslop)

| File | SHA-256 of the original |
|---|---|
| `banned_phrase_scan.py` | `492b2c1a871c447dae00705b41f6735d36e62a5b47273723cbea86114dc2a46a` |
| `structure_scan.py` | `a8ff628a85ac3fd601cb0caf297ad532722d54e7cdd64623357fa626bd872beb` |
| `_lang.py` | `957e64613d1d5ade2ed075830a88884493ed49786a4c55741e74e462ab2cf030` |
| `readability_metrics.py` | `aae683df79680b193280299b08ef972f73ac7615a5d6a739eae5b37f25f1b9b9` |

## The only change made

The originals find each other by adding their own folder to `sys.path`. Here they are modules
of a package, so those lines became package-relative imports:

- `banned_phrase_scan.py` and `structure_scan.py`: the two lines `HERE = Path(__file__).resolve().parent`
  and `sys.path.insert(0, str(HERE))`, the blank line after them and `from _lang import (` became
  `from ._lang import (`.
- `structure_scan.py`: `from readability_metrics import split_sentences` became
  `from .readability_metrics import split_sentences`.

`tests/test_unslop_scan.py` undoes those replacements and checks each file against the hash
above, so any other edit fails the build. To take a newer Unslop, read the new files in full,
copy them the same way and update the commit and hashes here.

## What was not copied

`silhouette_scan.py` (scores long essays against a reference data file in Unslop's test
fixtures), the preservation and voice-profile scripts, the test bench, and everything that
installs, fetches or calls another service. Nothing copied here opens a network connection or
starts a process.
