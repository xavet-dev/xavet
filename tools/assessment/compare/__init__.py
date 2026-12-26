"""XAVET's architecture-graph comparator core.

M3B-2a -- the half of M3B-2 that decides whether a candidate architecture graph contains what the
Reference Project Contract requires, and says what is wrong in machine-readable findings. It adds
**no verdict about a gate, no mapping to a criterion and no report**: producing findings is not
concluding an assessment, and that is M3C's step 8.

Three things are worth knowing before reading anything below.

* **Both sides of a comparison come from one reader.** The expected projection is *re-derived* by
  M3B-1b's `arxml/candidate.py` over the reference documents rather than converted from a committed
  expectation, so a difference between the two sides cannot be an artifact of two different
  readings. It costs coverage against the fact manifest, and that cost is measured and frozen rather
  than absorbed.
* **Computing a difference is not judging it.** `diff` is a pure function of two projections and a
  map that returns what differs and asserts nothing about whether that is acceptable; the oracle
  reads the difference *and the per-test policy* and produces findings. This is the reader's own
  split -- producing a graph is not judging it -- applied one level up.
* **Nothing here knows which reference it is comparing against.** Three identifier spaces meet in a
  comparison and this package holds none of the knowledge that joins them: the manifest's collection
  tokens, the file each fact came from and the coverage exceptions are all knowledge about EPB, and
  they live with the reference in `reference/epb/contract/architecture-join.yaml`. A source scan
  keeps this package clean of them.

An intentionally empty package marker. The package's surface is the modules below it; re-exporting
names here would create a second way to spell each of them.
"""
