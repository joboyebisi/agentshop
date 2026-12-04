"""Apply exact text replacements to a file (line-ending agnostic). Usage: python scripts/_patch.py <file> <json-pairs-file>"""
import json
import pathlib
import sys

path, pairs_file = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
raw = path.read_bytes().decode("utf-8")
crlf = "\r\n" in raw
text = raw.replace("\r\n", "\n")
missing = 0
for old, new in json.loads(pairs_file.read_text(encoding="utf-8-sig")):
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    if old not in text:
        missing += 1
        print("MISSING:", old[:70].replace("\n", "\\n"))
        continue
    text = text.replace(old, new, 1)
path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
print(f"{path.name}: applied {len(json.loads(pairs_file.read_text(encoding='utf-8'))) - missing}, missing {missing}")
