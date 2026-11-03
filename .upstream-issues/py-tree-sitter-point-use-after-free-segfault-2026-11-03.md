# py-tree-sitter: 0.26.0 segfaults reading `Node.start_point` / `Node.text` while walking a tree

Upstream: py-tree-sitter (https://github.com/tree-sitter/py-tree-sitter). Existing issues: [#472](https://github.com/tree-sitter/py-tree-sitter/issues/472) "Segfault (use-after-free) in 0.26.0 during repeated Node ancestor traversal across files (regression from 0.25.x)" (closed, fixed on master in July 2026) and [#505](https://github.com/tree-sitter/py-tree-sitter/issues/505) "Segfault (non-deterministic) when reading `Point.row` while walking a tree, 0.26.0" (closed, "Try master"). [#500](https://github.com/tree-sitter/py-tree-sitter/issues/500) asks for a 0.26.1 with the fix (open).

Seen on: 0.26.0, the latest PyPI release (uploaded 2026-06-30), in the project's Poetry venv and in a clean `python -m venv` with only `tree-sitter==0.26.0 tree-sitter-gdscript==6.1.0`. Not seen on 0.25.2, nor on master at 2e556e5 (core 808e4b1f) built from source, which still calls itself 0.26.0.

## What happens

Parsing a Godot script with tree-sitter-gdscript and reading each top-level node's name field kills the interpreter with SIGSEGV. The faulting frame moves between runs (`PyObject_RichCompare`, a list index in pure Python, `Node.text`), the usual sign of a freed object still being read:

```python
# ts_walk.py
import sys
from pathlib import Path
import tree_sitter_gdscript, tree_sitter as ts
src = Path(sys.argv[1]).read_bytes()
tree = ts.Parser(ts.Language(tree_sitter_gdscript.language())).parse(src)
for c in tree.root_node.named_children:
    print(c.type, c.start_point.row + 1, flush=True)
    for f in ("name", "body", "left"):
        x = c.child_by_field_name(f)
        if x is not None:
            print("  text", (x.text or b"")[:20], flush=True)
```

```sh
python -m venv v26 && v26/bin/pip install tree-sitter==0.26.0 tree-sitter-gdscript==6.1.0
for i in $(seq 30); do v26/bin/python -I ts_walk.py main.gd >/dev/null 2>&1; [ $? -eq 139 ] && echo segv; done | wc -l
```

On `main.gd` (a 627-line Godot 4 script) that counts 30/30 on 0.26.0, 0/30 on 0.25.2 and 0/30 on master 2e556e5. Line-based reduction keeps a 258-line crashing slice; the crash depends on how many nodes have been walked, not on any one construct, which matches #505's synthetic C repro.

`cg outline` of any non-trivial `.gd` file exited 139 with no output.

## Local patch

`pyproject.toml` pins `tree-sitter (>=0.25.2,<0.26)`; `tree-sitter-gdscript` 6.1.0 loads on 0.25.2. Drop the upper bound once a release after 0.26.0 includes the #472 fix (check with the loop above).

## Suggested fix upstream

None needed in code: master has the fix. A 0.26.1 release (#500) is what is missing.
