# Static mutation proposals

`generate_candidates` never executes or verifies source. `input_domain='json'`
opts into an additional `ordered_unique_json` candidate for a narrowly matched,
undecorated, top-level synchronous function with one ordinary parameter, an
optional docstring, and exactly the catalog-style empty-list / for / membership
check / append / return body. Names may differ, but must be distinct. Other
function signatures, wrappers and loop variations are not recognized. Existing
literal strategies are independent of this option.

The caller asserts that the argument is an exact built-in list recursively
containing only exact built-in JSON values: `None`, booleans, integers, finite
floats, strings, lists and dictionaries with string keys. No subclasses, cycles,
non-finite numbers or custom equality are supported. This contract is not
validated at runtime. Normal, unmodified Python builtins and import behavior are
assumed; tracing, introspection, resource exhaustion and implementation details
are outside the modeled behavior. Outside this domain no equivalence is claimed.

The replacement preserves first-occurrence order by appending the original values.
It uses a set for scalars, retaining Python's equality among booleans and numbers
(including signed zero), and a separate list membership scan for arrays and
objects, including nested unhashable JSON values. JSON scalars cannot equal JSON
arrays or objects. Composite-heavy inputs remain quadratic, and no speedup is
promised. All proposals remain `verified=False`; independent behavioral
validation and measurement in a suitably isolated environment are required.
Source and AST limits apply to both original and candidate. Comments inside a
replaced loop are lost.

The unit tests inspect generated syntax and metadata without running candidates
on the host; they do not establish behavioral equivalence or performance.
