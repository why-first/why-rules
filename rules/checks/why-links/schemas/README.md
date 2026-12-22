# Vendored Why schemas

These JSON files are byte-for-byte copies from the
[Why specification at `8fe910ab77b87050f5a5dfb76df2e887029eded0`](https://github.com/why-first/why/tree/8fe910ab77b87050f5a5dfb76df2e887029eded0/spec).
Update them alongside the copies in [Why artifacts](../../why-artifacts/schemas/README.md).

`check.py` validates against these schemas without a JSON Schema library: it supports only the
types in `JSON_TYPES` and the keywords that `validate()` handles. When an updated schema uses
another type or keyword, extend `check.py` and its tests in the same change.
