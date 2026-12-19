"""Explicit audience and time scoped retrieval shared by search and context."""

from collections import Counter
from math import log
import json
import re

from . import decisions, notes, providers, retrieval as r
from .context import EXCERPT_FIELDS, _position, _verify
from .retrieval import _require


_MODES = ("lexical", "trigram", "semantic", "fallback", "hybrid")
_NEGATIVE = re.compile(r"^(?:degil\w*|yok|not|never|hayir|\w{2,}(?:m[ae](?:yin|yiniz|sin|sinlar|di|dik|yacak|yecek|z|zlar|meli|mali)|m[iu]yor\w*))$")
_FILLER = {"kac", "kactir", "miydi", "midir", "nedendi", "neydi", "karar", "guncel", "durum",
           "hakkinda", "belirt", "anlat", "hangisiydi", "konusu", "son", "karari", "ozetle"}


def _scoped_lines(masked, scope, day, grants):
    """Discard identifiable hidden rows before validating their record fields."""
    lines = masked.split("\n")
    for index, line in enumerate(lines):
        if not line.lstrip().startswith("{"):
            continue
        row = json.loads(line, object_pairs_hook=decisions.unique_object)
        withheld = grants is not None and row.get("id") not in grants
        if withheld:
            try:
                decisions.identifier(row.get("id"))
                decisions.scope(row.get("scope"))
                decisions.day(row.get("date"))
                if "supersedes" in row:
                    decisions.identifier(row["supersedes"])
            except ValueError:
                lines[index] = ""
                continue
        if scope != "owner" and row.get("scope") not in (None, "shared", scope):
            decisions.scope(row["scope"])
            lines[index] = ""
        elif "date" in row:
            decisions.day(row["date"])
            if row["date"] > day:
                lines[index] = ""
        if withheld and lines[index]:
            # Keep just enough chain metadata to block a partly granted chain.
            stub = {field: row.get(field) for field in ("id", "scope", "date")}
            if "supersedes" in row and row.get("kind") != "hypothesis":
                stub["supersedes"] = row["supersedes"]
            lines[index] = json.dumps(dict(stub, kind="decision", text="-"), ensure_ascii=False)
    return "\n".join(lines)


_EDGES = ("links", "conflicts", "revisit", "supersedes")


def _project_line(line, row):
    """Preserve literal source tokens. Only graph fields may need filtering."""
    decoder = json.JSONDecoder()
    fields = []
    opening = line.index("{") + 1
    while line[opening] in " \t":
        opening += 1
    index = opening
    while True:
        start = index
        while line[index] in " \t":
            index += 1
        field, index = decoder.raw_decode(line, index)
        index = line.index(":", index) + 1
        while line[index] in " \t":
            index += 1
        _, index = decoder.raw_decode(line, index)
        while line[index] in " \t":
            index += 1
        if field not in _EDGES:
            fields.append(line[start:index].strip(" \t"))
        if line[index] == "}":
            break
        index += 1
    for field in _EDGES:
        if field in row:
            fields.append(json.dumps(field) + ": " + json.dumps(row[field]))
    return line[:opening] + ", ".join(fields) + line[index:]


def _prepare(data):
    required = {"documents", "query", "today", "audience", "ranking", "access"}
    optional = {"as_of", "grants", "prose_dates", "max_document_chars", "max_encoder_texts"}
    _require(type(data) is dict and required <= data.keys() <= required | optional)
    audience, grants = data["audience"], data.get("grants", [])
    r.validate_scope(audience, grants)
    day = data.get("as_of", data["today"])
    decisions.day(data["today"])
    decisions.day(day)
    query = decisions.string(data["query"]).strip()
    _require(day <= data["today"] and query and len(data["query"]) <= 512 and "\0" not in query)
    _require(data["ranking"] in _MODES)
    for field in ("max_document_chars", "max_encoder_texts"):
        if field in data:
            _require(type(data[field]) is int and data[field] >= 0)

    raw, access, dates = data["documents"], data["access"], data.get("prose_dates", {})
    _require(type(raw) is dict and type(access) is dict and type(dates) is dict)
    for source, allowed in access.items():
        _require(r.valid_source_name(source) and type(allowed) is list)
        for name in allowed:
            r.validate_scope(name, [])
        _require(len(allowed) == len(set(allowed)))
    for source, date in dates.items():
        _require(r.valid_source_name(source))
        decisions.day(date)
    approved = {name: text for name, text in raw.items() if audience in access.get(name, ())}
    _require(all(type(text) is str for text in approved.values()))
    documents = r._documents(approved)
    # A date on a record says nothing about neighboring prose.
    prose = {s: doc for s, doc in documents.items()
             if dates.get(s) == day or ("as_of" not in data and s not in dates)}
    records, positions = {}, {}
    worker = audience.startswith("worker:")
    scope = "project:" + audience.split(":", 1)[1] if worker else audience
    for source, (_, _, masked) in documents.items():
        try:
            masked = _scoped_lines(masked, scope, day, grants if worker else None)
            parsed = notes.parse_numbered(masked, source, allow_projects=True)
        except (ValueError, RecursionError):
            raise ValueError("Invalid record view") from None
        for number, row in parsed:
            decisions.validate(row, scoped=True)
            key = row["id"]
            _require(key not in records)
            records[key], positions[key] = row, (source, number)
    if worker:
        rows = r._worker_records(records, scope, set(grants), day)
    else:
        rows = list(decisions.visible_records(records, scope, day, legacy=False).values())
    view = decisions.snapshot(dict(version=1, scope="owner", query="", as_of=day, records=rows))
    # Use the authorized line, never a hidden link, for budgeting and proof.
    projection = {}
    for row in rows:
        source, number = positions[row["id"]]
        lines = documents[source][0]
        if audience != "owner" or "as_of" in data:
            for field in _EDGES:
                if not row.get(field):
                    row.pop(field, None)
            lines[number - 1] = _project_line(lines[number - 1], row)
        projection[row["id"]] = lines[number - 1]
    if "max_document_chars" in data:
        size = sum(map(len, projection.values())) + sum(
            len(lines[n-1]) for lines, plain, _ in prose.values() for n, _ in plain)
        if size > data["max_document_chars"]:
            raise ValueError("Exceeded max_document_chars")
    # Bind only the authorized projection. Full document hashes stay owner-only.
    payload = dict(query=query, day=day, audience=audience, grants=sorted(grants),
                   ranking=data["ranking"], historical="as_of" in data,
                   lines=projection, records=[(positions[row["id"]], row) for row in rows],
                   prose={s: [(n, doc[0][n-1]) for n, _ in doc[1]] for s, doc in prose.items() if doc[1]})
    if audience == "owner":
        payload["snapshot"] = r.snapshot_sha256(approved)
    return documents, view, positions, list(r._passages(prose)), payload


_CALENDAR = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:ocak|subat|mart|nisan|mayis|haziran|temmuz|agustos|"
    r"eylul|ekim|kasim|aralik)(?:\s+\d{4})?)(?:['’]\w+)?\b")
_GROUPING = re.compile(r"(?<=\d)\.(?=\d{3}(?:\D|$))")
_POSSESSIVE = re.compile(r"(?<=.{3})(lar|ler)(?:imiz|umuz|iniz|unuz)(?:in|un)$")
_SUFFIX = re.compile(r"(?<=.{4})(s[iu])(?:n[iu]|n[iu]n)$")
_ORDINAL_FORMS = ("birinci", "ikinci", "ucuncu", "dorduncu", "besinci", "altinci",
                  "yedinci", "sekizinci", "dokuzuncu", "onuncu")
_ORDINAL_NUMBERS = {form: str(number) for number, form in enumerate(_ORDINAL_FORMS, 1)}
_ORDINAL_WORD = re.compile(
    r"(?<![\w.,/-])(?P<prefix>(?:(?:on|yirmi|otuz|kirk|elli|altmis|yetmis|seksen|doksan|"
    r"yuz|bin|milyon|milyar|trilyon)\s+)*)(?P<form>[1-9][0-9]*['’][iu]?nc[iu]|"
    + "|".join(_ORDINAL_FORMS) + r")"
    r"(?:s[iu](?:n[aeiu]|n[iu]n|nd[ae]n?|yl[ae])?|y[aeiu]|n[iu]n|d[ae]n?|yl[ae]|"
    r"m[iu]z|n[iu]z|m|n|l[ae]r(?:d[ae]n?|[iu]|[ae])?)?(?!\w)")
_NUMBER_CONTEXT = (r"ocak|subat|mart|nisan|mayis|haziran|temmuz|agustos|eylul|ekim|kasim|"
                   r"aralik|kg|gr|mg|km|cm|mm|ml|ton|litre|lira|tl")
_ORDINAL_DOTTED = re.compile(
    r"(?<![\w.,/-])(?P<form>[1-9][0-9]*)\.(?=[ \t]+(?!(?:" + _NUMBER_CONTEXT + r")\b)[a-z])")
_NUMBERED_LABEL = re.compile(
    r"\b(?P<label>rev(?:izyon)?|surum)[ \t]+(?P<form>[1-9][0-9]*)"
    r"(?![\w/'’-]|[.,]\d)(?![.,]?[ \t]+(?:" + _NUMBER_CONTEXT +
    r"|usd|euro|dakika|saat|gun|derece|amper|volt|watt|adet)\b)")
_NUMBER_SENTENCE_END = re.compile(
    r"(?<!\S)(?P<base>(?P<previous>\S+)[ \t]+[1-9][0-9]*)\.(?=[ \t]+(?P<following>[A-ZÇĞİÖŞÜ]\w*))")


def _fold_terms(text):
    # Use the original capitalization to preserve a cardinal at a sentence boundary.
    def sentence_boundary(match):
        following = _stem(r._fold(match["following"]))
        previous = _stem(r._fold(match["previous"].rstrip(":")))
        if following in {"rev", "revizyon", "surum"} and previous not in {"sayi", "sayis", "adet", "miktar"}:
            return match[0]
        return match["base"] + " "

    return r._fold(_NUMBER_SENTENCE_END.sub(sentence_boundary, text))


def _extract_ordinals(text):
    # Ordinal terms occupy a distinct namespace from literal cardinal numbers.
    ordinals = set()

    def replace(match):
        form = match["form"]
        prefix = match.groupdict().get("prefix", "").split()
        number = _ORDINAL_NUMBERS.get(form, re.split(r"['’]", form, 1)[0])
        ordinals.add("ordinal:" + "-".join([*prefix, number]))
        return " " + match.groupdict().get("label", "") + " "

    text = _ORDINAL_WORD.sub(replace, text)
    text = _ORDINAL_DOTTED.sub(replace, text)
    text = _NUMBERED_LABEL.sub(replace, text)
    if ordinals:
        text = re.sub(r"\brev\b", "revizyon", text)
    return text, ordinals


def _number_term(word):
    return word.isdigit() or word.startswith("ordinal:")


def _stem(word):
    word = _POSSESSIVE.sub(r"\1", word)
    word = re.sub(r"(?<=.{3})(lar|ler)(?:la|le)$", r"\1", word)
    word = _SUFFIX.sub(r"\1", word)
    if word.endswith(("isi", "usu")) and len(word) > 5 and word[-4] not in "aeiou":
        return word[:-1]
    return r._root(word)


def _features(text):
    text, ordinals = _extract_ordinals(_fold_terms(text))
    text = _GROUPING.sub("", text)
    text = re.sub(r"(?<=\d)(?=kg\b|mg\b|km\b|cm\b|mm\b|ml\b|tl\b)", " ", text)
    text = re.sub(r"°\s*c\b", " derece ", text)
    text = re.sub(r"\btl\b", " lira ", text)
    words = r._WORD.findall(r._ISO_DATE.sub(r"\1\2\3", text))
    negative = (any(_NEGATIVE.fullmatch(word) for word in words)
                or any(pair == ("devre", "disi") for pair in zip(words, words[1:])))
    exact = {word for word in words if (len(word) > 1 or word.isdigit())
             and word not in r._STOP and word not in _FILLER}
    # Keep polarity separately so an interrogative can retrieve either answer.
    stems = {re.sub(r"(?<=.{3})m[ae]y(?=acak$|ecek$)", "", word) for word in exact}
    return exact | ordinals, {_stem(word) for word in stems} | ordinals, negative


def _grams(word):
    return {word[i:i+3] for i in range(len(word)-2)}


def _similar(word, roots):
    if not 5 <= len(word) <= 48 or not word.isalpha():
        return False
    left = _grams(word)
    for other in roots:
        if abs(len(other) - len(word)) <= 1 and other.isalpha():
            right = _grams(other)
            if 2 * len(left & right) >= .55 * (len(left) + len(right)):
                return True
    return False


def _lexical(features, query, fuzzy):
    exact, roots, negative = query
    freq = Counter(term for _, terms, _ in features for term in terms)
    scores = []
    for i, (words, terms, neg) in enumerate(features):
        matches = roots & terms
        near = sum(_similar(word, terms) for word in roots - terms) if fuzzy else 0
        minimum = 3 if len(roots) >= 4 and not any(map(_number_term, roots)) else 2
        if len(matches) + near < min(minimum, len(roots)):
            continue
        score = sum(1 + log((1 + len(features))/(1 + freq[word])) for word in sorted(matches))
        score += .5 * near + .4 * len(words & exact) + .2 * (negative == neg)
        scores.append((-score, len(terms), i))
    return [i for _, _, i in sorted(scores)]


def _order(items, query, mode, encoder, threshold):
    """Rank individual versions then fuse by active identity."""
    folded = _fold_terms(query)
    # Determine intent before dropping question words from the matching terms.
    particle = re.compile(r"\bm[iu](?:d[iu]r|yd[iu](?:[km]|n(?:[iu]z)?)?|y[iu][mz]|s[iu]n(?:[iu]z)?)?\b")
    neutral = re.search(r"\b(?:ne|kac(?:ta)?|nasil\w*|hangi\w*|neden|kim(?:in|e|den)?|nere\w*|nerden)\b", folded)
    # Keep the noun "müdür" unless it follows another word and ends the question.
    first = len(folded) - len(folded.lstrip())
    # Preserve the unpunctuated Turkish noun before folding loses the umlauts.
    noun = query.rstrip().casefold().endswith("müdür")
    last = len(folded.rstrip().removesuffix("?").rstrip())

    def omit_particle(match):
        if match[0] == "mudur" and (noun or match.start() == first or match.end() != last):
            return match[0]
        return " "

    stripped = particle.sub(omit_particle, folded)
    question = stripped != folded
    normalized = _CALENDAR.sub(" ", stripped)
    normalized, ordinals = _extract_ordinals(normalized)
    normalized = re.sub(r"['’]\w+", "", normalized)
    normalized = re.sub(
        r"\b(?:olmus\w*|oldu|\w+inci(?:sine|si)|\w+indi|hangi\w*|nasil\w*|"
        r"nere\w*|nerden|zamana?|kacta|gunu|tarihinde|\w+(?:[iu]yoruz|acagiz|ecegiz|"
        r"[iu]yorduk?|iyoz|icaz))\b", " ", normalized)
    # A removed verb may carry the only negation in the sentence.
    exact, roots, _ = _features(normalized)
    q = exact | ordinals, roots | ordinals, _features(folded)[2]
    if not q[1]:
        return []
    numbers = {word for word in q[0] if _number_term(word)}
    enforce_polarity = not question and (q[2] or (not neutral and len(q[1]) > 1))
    units = q[0] & {"ton", "kg", "gr", "mg", "km", "cm", "mm", "ml", "litre", "lira", "usd",
                    "euro", "dakika", "saat", "gun", "derece", "amper", "volt", "watt"}
    texts, keys, features = [], [], []
    for key, text in items:
        f = _features(text)
        if not numbers <= f[0] or (numbers and not units <= f[0]) or (enforce_polarity and q[2] != f[2]):
            continue
        keys.append(key)
        texts.append(text)
        features.append(f)

    def unique(order):
        return list(dict.fromkeys(keys[i] for i in order))

    semantic = unique(r._semantic(texts, query, encoder, threshold)) if encoder is not None else []
    if mode == "semantic" or (mode == "fallback" and semantic):
        return semantic
    lexical = unique(_lexical(features, q, mode == "trigram"))
    if mode != "hybrid":
        return lexical
    scores = Counter()
    for ranking in (semantic, lexical):
        for place, key in enumerate(ranking, 1):
            scores[key] += 1 / (60 + place)
    return sorted(scores, key=scores.get, reverse=True)


def _history(view, key):
    while key in view.parent:
        key = view.parent[key]
        yield key


def _inputs(view):
    for tip in sorted(view.alerts):
        for key in (tip, *_history(view, tip)):
            row = view.records[key]
            text = "\n".join(row.get(field, "") for field in r.CARD_FIELDS).strip()
            yield tip, text


def _select(documents, view, positions, ranked, refs):
    locations = {}
    remaining = r.MAX_CHARS
    truncated = False

    def reserve(ref, card_rank=None, source_rank=None):
        nonlocal remaining, truncated
        if ref in locations:
            return True
        source, line = ref
        size = len(documents[source][0][line - 1])
        if size > remaining or len(locations) >= r.MAX_LINES:
            truncated = True
            return False
        remaining -= size
        locations[ref] = dict(source=source, line=line, card_rank=card_rank, source_rank=source_rank)
        return True

    def excerpt(key):
        row = view.records[key]
        return {field: row[field] for field in EXCERPT_FIELDS if field in row} | {"line": positions[key][1]}

    cards = []
    for key in ranked:
        if len(cards) == r.MAX_CARDS:
            truncated = True
            break
        if reserve(positions[key], card_rank=len(cards)+1):
            cards.append(dict(excerpt(key), alerts=[], evidence=[], history=[], related=[]))
    for card in cards:
        key = card["id"]
        for alert in sorted(view.alerts[key]):
            if ":" in alert:
                other = alert.split(":", 1)[1]
                fresh = positions[other] not in locations
                if not reserve(positions[other]):
                    continue
                if fresh:
                    card["evidence"].append(excerpt(other))
            card["alerts"].append(alert)
        for field, keys in (("history", _history(view, key)),
                            ("related", sorted(set(view.records[key].get("links", ())) & view.alerts.keys()))):
            for other in keys:
                ref = positions[other]
                if ref not in locations and reserve(ref):
                    card[field].append(excerpt(other))
    candidates = []
    for ref in dict.fromkeys(refs):
        if reserve(ref, source_rank=len(candidates)+1):
            candidates.append(locations[ref])
    return cards, candidates, list(locations.values()), truncated


def _seal(payload, result):
    return r.snapshot_sha256([payload, result])


def run(data, *, context=False, encoder=None, threshold=None, provider_config=None,
        trust_provider_code=False, allow_provider_network=False, trust_local_model_code=False):
    documents, view, positions, passages, payload = _prepare(data)
    mode, query = payload["ranking"], payload["query"]
    cards = list(_inputs(view))
    permissions = (trust_provider_code, allow_provider_network, trust_local_model_code)
    _require(all(type(flag) is bool for flag in permissions))
    supplied = encoder is not None or provider_config is not None
    _require(mode not in ("semantic", "hybrid") or supplied)
    _require(mode not in ("lexical", "trigram") or not supplied)
    count = sum(len(batch)+1 for batch in (cards, passages) if batch)
    if supplied and count > data.get("max_encoder_texts", count):
        raise ValueError("Exceeded max_encoder_texts")
    if provider_config is not None:
        _require(encoder is None and threshold is None)
        encoder, threshold = providers.create(provider_config, trust_provider_code=trust_provider_code,
                                              allow_provider_network=allow_provider_network,
                                              trust_local_model_code=trust_local_model_code)
    else:
        _require(not any(permissions) and (threshold is None or encoder is not None))
        threshold = r.THRESHOLD if threshold is None else providers.validate_threshold(threshold)
    ranked = _order(cards, query, mode, encoder, threshold)
    plain = _order([(i, text) for i, (text, _) in enumerate(passages)], query, mode, encoder, threshold)
    refs = (ref for i in plain for ref in passages[i][1])
    cards, candidates, locations, truncated = _select(documents, view, positions, ranked, refs)
    if context:
        historical = payload["historical"]
        status = "recorded" if cards else "candidate" if candidates else "unknown"
        if truncated or any(view.alerts[card["id"]] for card in cards):
            status = "review"
        return dict(version=1, route="history" if historical else "record" if cards else "local",
                    as_of=payload["day"], mode="history" if historical else "current", cards=cards,
                    candidates=candidates, warnings=["truncated"] if truncated else [],
                    status=status, truncated=truncated)
    result = dict(action="inspect_sources" if locations else "review" if truncated else "no_evidence",
                  locations=locations,
                  truncated=truncated)
    if "snapshot" in payload:
        result["snapshot_sha256"] = payload["snapshot"]
    result["evidence_sha256"] = _seal(payload, result)
    return result


def verify(data):
    """Compare against the application's original result before checking literal quotes."""
    review = {"status": "review", "locations": []}
    try:
        _require(data.keys() == {"request", "result", "claims"} and type(data["result"]) is dict)
        result = data["result"].copy()
        documents, _, _, _, payload = _prepare(data["request"])
        expected = result.pop("evidence_sha256")
        _require(expected == _seal(payload, result))
        if payload["audience"] != "owner" or payload["historical"]:
            # A visible physical JSON line can also contain a filtered link ID.
            # Restrict historical and filtered quotes to exposed record values.
            public = {ref: row for ref, row in payload["records"]}
            for claim in data["claims"]:
                row = public.get(_position(claim))
                if row is None:
                    continue
                values = [row.get(field, "") for field in EXCERPT_FIELDS if field not in ("alternatives", "source")]
                values.extend(row.get("alternatives", []))
                if not any(claim["quote"] in value for value in values):
                    return review
        return _verify(dict(documents={s: "".join(doc[0]) for s, doc in documents.items()},
                            locations=result["locations"], claims=data["claims"]))
    except (ValueError, TypeError, KeyError, RecursionError):
        return review
