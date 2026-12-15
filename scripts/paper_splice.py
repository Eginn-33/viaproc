"""Copy generated tables into the paper.

    python scripts/paper_splice.py paper/eval-tables.md paper/viaproc-paper.md

The paper marks every place that takes a table with a pair of comment lines

    <!-- table 2 transposed -->
    <!-- /table -->

and this script replaces whatever stands between them by the body of that table from the generated file
(`scripts/paper_tables.py` writes it). `transposed` turns a table that has one row per corpus into one that has
one column per corpus, so that it fits a page. `drop=a,b` leaves out the columns (rows, when transposed) whose
header is listed (write `_` for a space in a header). Running the script again after regenerating the tables refreshes the paper; text outside the
markers is never touched.
"""
import re
import sys
from pathlib import Path


def read_tables(text):
    """{'2b': [header cells, row cells, ...]} for every '**Table N. ...**' block of the generated file."""
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"\*\*Table (\w+)\.", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur and line.startswith("|"):
            if not re.fullmatch(r"\|(-+\|)+", line.strip()):
                out[cur].append([c.strip() for c in line.strip().strip("|").split("|")])
        elif cur and line.strip() and out[cur]:
            cur = None
    return out


def render(rows):
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return out


def main():
    tables = read_tables(Path(sys.argv[1]).read_text(encoding="utf-8"))
    paper = Path(sys.argv[2])
    out, skipping, n = [], False, 0
    for line in paper.read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"<!-- table (\w+)( .*?)? -->", line.strip())
        if m:
            name, opts = m.group(1), (m.group(2) or "").split()
            if name not in tables or not tables[name]:
                sys.exit(f"no table {name} in {sys.argv[1]}")
            rows = [list(r) for r in tables[name]]
            drop = set()
            for o in opts:
                if o.startswith("drop="):
                    drop |= {d.replace("_", " ") for d in o[5:].split(",")}
            keep = [i for i, h in enumerate(rows[0]) if h not in drop]
            missing = drop - set(rows[0])
            if missing:
                sys.exit(f"table {name}: no column {sorted(missing)}")
            rows = [[r[i] for i in keep] for r in rows]
            if "transposed" in opts:
                rows = [list(col) for col in zip(*rows)]
                rows[0][0] = ""
            out += [line, ""] + render(rows) + [""]
            skipping, n = True, n + 1
            continue
        if line.strip() == "<!-- /table -->":
            skipping = False
        if not skipping:
            out.append(line)
    if skipping:
        sys.exit("a table marker is not closed")
    paper.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    print(f"{n} tables written into {paper}")


if __name__ == "__main__":
    main()
