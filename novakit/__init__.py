"""Nova's code, as a package. nova.py at the repo root stays the entry module (Nova.app runs `python -u nova.py`)
and `import nova` stays nova.py: this package has another name, so it never shadows it, and the `nova` command
(a shell script at the root) keeps its file name. This file imports nothing, so importing one piece never loads
the rest.
"""
