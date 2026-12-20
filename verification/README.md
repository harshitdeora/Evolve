# Bounded integer expression equivalence

Install the real solver with `python -m pip install -r verification/requirements.txt`.
`check_equivalence(original, candidate, bounds, timeout_ms=1000)` accepts Python
expression strings, not function definitions or executable code. It parses an AST;
it never calls `eval` or `exec`. The only supported syntax is integer literals,
variable names, unary `+`/`-`, and binary `+`, `-`, `*`. Booleans, calls,
attributes, indexing, comparisons, division, modulo, exponentiation, and all
other constructs are unsupported. Expressions are limited to 10,000 characters,
1,000 AST nodes and 1,024-bit integer literals.

Each name appearing in either expression must have an inclusive `(lower, upper)`
bound in the supplied mapping. All variables and all intermediate results are
mathematical integers, corresponding to Python's arbitrary-precision integers;
there are no overflow, floating-point, side-effect, exception, resource, or
external-state semantics. The caller is responsible for ensuring inputs really
are integers and satisfy the bounds, and for connecting expressions to the
actual code under examination. Extra bounds are ignored. This is not function
or program equivalence, nor a proof outside the stated bounds. An `equivalent`
result requires Z3 to prove that inequality has no solution under those bounds;
nonlinear multiplication can lead to timeout or an inconclusive result.

Statuses are `equivalent`, `counterexample` (with an integer assignment for all
referenced names), `unsupported` (including missing bounds), `timeout`,
`unknown` (other solver inconclusiveness), and `unavailable` (Z3 cannot be
imported). None except `equivalent` is a proof. Invalid bounds or timeout raise
`ValueError`. The timeout applies to Z3's check, not parsing or translation, and
is not a process-level resource or wall-clock guarantee. This module is not a
sandbox and does not execute candidates or independently validate their behavior.

Example:

```python
from verification import check_equivalence
result = check_equivalence('x * (x + 1)', 'x*x + x', {'x': (-10, 10)})
assert result.status == 'equivalent'
```
