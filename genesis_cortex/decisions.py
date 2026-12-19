"""CORTEX v1: read-only decision snapshots and scope filtering."""
import json
import re
import sys
import unicodedata
from datetime import date
from typing import NamedTuple


_REQUIRED = {'id', 'source', 'text', 'date', 'kind'}
_EDGES = ('links', 'conflicts', 'revisit')
_ALLOWED = _REQUIRED | {'reason', 'alternatives', 'outcome', 'until', 'due',
                        'done', 'supersedes', *_EDGES}
_KINDS = ('decision', 'fact', 'hypothesis', 'promise')


def require(ok):
    if not ok:
        raise ValueError('Invalid request')


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj)
        obj[key] = value
    return obj


def string(value):
    require(isinstance(value, str))
    value.encode('utf-8')  # Reject lone surrogate code points from JSON escapes.
    return value


def identifier(value):
    require(re.fullmatch(r'[A-Za-z0-9_-]+', string(value)))


def day(value):
    require(date.fromisoformat(string(value)).isoformat() == value)


def fold(value):
    return unicodedata.normalize('NFC', value).replace('I', 'ı').replace('İ', 'i').casefold()


def scope(value):
    require(re.fullmatch(r'owner|shared|project:[^:\s\x00]+', string(value)))


def legacy_id(value):
    require(string(value).strip())


def validate(record, *, scoped=False, legacy=False):
    required = _REQUIRED | {'scope'} if scoped else _REQUIRED
    allowed = _ALLOWED | {'scope', 'topic'} if scoped else _ALLOWED
    require(isinstance(record, dict) and required <= record.keys() <= allowed)
    check_id = legacy_id if legacy else identifier
    check_id(record['id'])
    require(record['kind'] in _KINDS or (scoped and record['kind'] == 'observation'))
    if scoped:
        scope(record['scope'])
        string(record.get('topic', ''))
    for field in ('source', 'text'):
        require(string(record[field]).strip())
    for field in ('reason', 'outcome'):
        string(record.get(field, ''))
    for field in ('date', 'until', 'due'):
        if field in record:
            day(record[field])
    require(type(record.get('done', False)) is bool)
    if 'supersedes' in record:
        check_id(record['supersedes'])
    for field in ('alternatives', *_EDGES):
        values = record.get(field, [])
        require(isinstance(values, list))
        for value in values:
            if field == 'alternatives':
                string(value)
            else:
                check_id(value)


def visible_records(records, caller, as_of, *, legacy):
    # Remove out-of-scope links before computing history and signals.
    visible = {key: row.copy() for key, row in records.items()
               if (caller == 'owner' or row['scope'] in ('shared', caller))
               and (not legacy or row['date'] <= as_of)}
    for row in visible.values():
        for field in _EDGES:
            if field in row:
                row[field] = [key for key in row[field] if key in visible]
        if row.get('supersedes') not in visible:
            row.pop('supersedes', None)
    return visible


class MultipleSuccessors(ValueError):
    """A visible predecessor has more than one replacement."""


def timeline(records, as_of, *, legacy=False):
    """Validate the graph and map each historical record to its tip as of the date."""
    parent = {}
    replaced = set()
    for key, row in records.items():
        for field in _EDGES:
            require(all(target in records for target in row.get(field, ())))
        if 'supersedes' not in row:
            continue
        old = row['supersedes']
        require(old in records)
        if row['kind'] == 'hypothesis':
            continue
        previous = records[old]
        if row.get('scope') != previous.get('scope'):
            # A private decision can replace a shared decision only in the owner's view.
            if not (row['scope'] == 'owner' and previous['scope'] == 'shared'
                    and row['kind'] == previous['kind'] == 'decision'):
                continue
        if not legacy:
            require(previous['kind'] == row['kind'] and previous['date'] <= row['date'])
        if old in replaced:
            raise MultipleSuccessors('Invalid request: multiple successors')
        replaced.add(old)
        parent[key] = old

    # Branching is forbidden. Walking backward from every tip leaves only cycles unvisited.
    ends = {}
    visited = 0
    for tip in records.keys() - replaced:
        node = tip
        current = None
        while node is not None:
            visited += 1
            if records[node]['date'] <= as_of:
                if current is None:
                    current = node
                ends[node] = current
            node = parent.get(node)
    require(visited == len(records))
    return parent, ends


class Snapshot(NamedTuple):
    records: dict
    parent: dict
    alerts: dict
    signals: list
    query: str


def snapshot(request, *, legacy=False):
    fields = {'version', 'as_of', 'query', 'records'}
    require(isinstance(request, dict) and fields <= request.keys() <= fields | {'scope'})
    scoped = 'scope' in request
    if scoped:
        scope(request['scope'])
    require(type(request['version']) is int and request['version'] == 1)
    today = request['as_of']
    day(today)
    query = fold(string(request['query']).strip())
    require(isinstance(request['records'], list))
    records = {}
    for row in request['records']:
        validate(row, scoped=scoped, legacy=legacy)
        require(row['id'] not in records)
        records[row['id']] = row

    if scoped and (legacy or request['scope'] != 'owner'):
        records = visible_records(records, request['scope'], today, legacy=legacy)
    parent, ends = timeline(records, today, legacy=legacy)
    signals = []
    completed = set()
    alerts = {}
    for key, row in records.items():
        if key not in ends:
            continue
        inactive = False
        for label, applies in [('stale', row.get('until', today) < today),
                               ('superseded', ends[key] != key),
                               ('hypothesis', row['kind'] == 'hypothesis')]:
            if applies:
                signals.append(dict(type=label, id=key))
                inactive = True
        if row['kind'] == 'promise' and row.get('done', False):
            completed.add(key)
            continue
        if inactive:
            continue
        alerts[key] = set()
        if row['kind'] == 'promise' and 'due' in row and row['due'] <= today:
            alerts[key].add('due')
            signals.append(dict(type='due', id=key))

    active = alerts.keys()
    for key in active:
        row = records[key]
        if legacy:
            for field in ('links', 'conflicts'):
                if field in row:
                    row[field] = [target for target in row[field] if target not in completed]
        if row['kind'] == 'decision':
            if not row.get('reason', '').strip():
                alerts[key].add('missing-reason')
            for condition in row.get('revisit', ()):
                tip = ends.get(condition)
                if tip != condition and tip in active:
                    alerts[key].add('revisit:' + tip)
        for other in row.get('conflicts', ()):
            if other in active and other != key:
                alerts[key].add('conflict:' + other)
                alerts[other].add('conflict:' + key)

    signals.extend(dict(type='conflict', id=key) for key in active
                   if any(alert.startswith('conflict:') for alert in alerts[key]))
    return Snapshot(records, parent, alerts, signals, query)


def matches(row, query):
    return any(query in fold(row.get(field, '')) for field in ('text', 'reason', 'topic'))


def evaluate(request):
    records, parent, alerts, _, query = snapshot(request)
    cards = []
    for key in sorted(alerts):
        row = records[key]
        reason = row.get('reason', '')
        if query and not matches(row, query):
            continue
        history = []
        node = key
        while node in parent:
            node = parent[node]
            history.append(node)
        card = dict(id=key, source=row['source'], reason=reason, history=history,
                    related=sorted(alerts.keys() & set(row.get('links', ()))),
                    alerts=sorted(alerts[key]))
        if 'scope' in request:
            card.update({field: row[field] for field in ('scope', 'kind', 'topic') if field in row})
        cards.append(card)
    return {'version': 1, 'cards': cards}


def main():
    try:
        request = json.loads(sys.stdin.buffer.read().decode('utf-8'), object_pairs_hook=unique_object)
        result = evaluate(request)
    except (ValueError, RecursionError):
        print('Invalid request', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
