# Vendored Why schemas

These JSON files are byte-for-byte copies from the
[Why specification at `dd3e198ead575956b3a8de3c464581c95675a885`](https://github.com/why-first/why/tree/dd3e198ead575956b3a8de3c464581c95675a885/spec).
Update them alongside the copies in [Why artifacts](../../why-artifacts/schemas/README.md).

`check.py` validates against these schemas without a JSON Schema library: it supports only the
types in `JSON_TYPES` and the keywords that `validate()` handles. When an updated schema uses
another type or keyword, extend `check.py` and its tests in the same change.
