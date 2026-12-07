"""Run selected code cells of the pipeline notebook outside Colab.

The notebook stays the single source of the pipeline's logic: the scheduled jobs execute its cells,
found by a marker string, in one shared namespace. Only settings are replaced, by exact text, before a
cell runs (paths, the publication window, the output folder). A replacement that no longer matches
raises an error, so a renamed setting in the notebook is caught instead of silently ignored.
"""
import json
import re
from pathlib import Path


class NotebookRunner:
    def __init__(self, notebook_path):
        self.path = Path(notebook_path)
        cells = json.loads(self.path.read_text(encoding="utf-8"))["cells"]
        self.code = ["".join(c["source"]) for c in cells if c["cell_type"] == "code"]
        self.ns = {"__name__": "newsintel_notebook", "display": _display}

    def cell(self, marker):
        found = [c for c in self.code if marker in c]
        if len(found) != 1:
            raise LookupError(f"Notebook cell marker {marker!r} matched {len(found)} cells; expected exactly 1.")
        return found[0]

    def run(self, marker, replace=None, regex=None):
        """Execute one cell. `replace`: {old text: new text}; `regex`: {pattern: replacement}."""
        source = self.cell(marker)
        for old, new in (replace or {}).items():
            if source.count(old) != 1:
                raise LookupError(f"In cell {marker!r}: text to replace found {source.count(old)} times: {old[:80]!r}")
            source = source.replace(old, new)
        for pattern, new in (regex or {}).items():
            source, n = re.subn(pattern, new, source, flags=re.M)
            if n != 1:
                raise LookupError(f"In cell {marker!r}: pattern matched {n} times: {pattern!r}")
        # IPython magics (%pip, !cmd) cannot run outside a notebook; the environment provides the packages.
        source = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(("%", "!")))
        exec(compile(source, f"<notebook cell {marker}>", "exec"), self.ns)
        return self.ns


def _display(obj, *args, **kwargs):
    """Stand-in for IPython's display(): print a short text form into the log."""
    try:
        text = obj.to_string(max_rows=20, max_cols=12) if hasattr(obj, "to_string") else str(obj)
    except Exception:
        text = repr(obj)
    print(text[:4000])
