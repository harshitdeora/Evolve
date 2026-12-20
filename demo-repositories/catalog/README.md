# Sample catalog workload

A small, intentionally inefficient Python workload with explicit behavior tests. It is a local fixture, not a separate Git repository until initialized by a user. Run `python -m unittest discover -s demo-repositories/catalog -v` from the workspace root. Input-order and unhashable cases intentionally expose unsafe set-based replacements. There are no benchmark results or evolution claims here.
