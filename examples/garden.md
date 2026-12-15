# Greenhouse log

The greenhouse filter uses a mesh screen.

```cortex
{"id":"delivery-first","kind":"fact","scope":"shared","date":"2026-04-01","text":"Delivery takes ten days.","topic":"delivery"}
{"id":"pump","kind":"decision","scope":"shared","date":"2026-04-02","text":"Borrow a pump for opening day.","reason":"Delivery takes ten days and the greenhouse opens in five.","revisit":["delivery-first"]}
{"id":"delivery-now","kind":"fact","scope":"shared","date":"2026-04-03","text":"Delivery takes two days.","topic":"delivery","supersedes":"delivery-first"}
{"id":"filter-check","kind":"promise","scope":"shared","date":"2026-04-03","text":"Inspect the filter.","due":"2026-04-04"}
```
