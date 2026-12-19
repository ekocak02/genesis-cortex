"""Rank authorized Markdown sources and active decision cards in memory."""

from collections import defaultdict
from collections.abc import Mapping, Set
from hashlib import sha256
from html import unescape
import json
from math import fsum, hypot, isfinite
from numbers import Real
import re
import unicodedata

from . import decisions, notes, providers


MAX_LINES, MAX_CHARS, MAX_CARDS = 40, 5000, 3
THRESHOLD = providers.DEFAULT_THRESHOLD
CARD_FIELDS = ("text", "reason", "topic")
EXTRA_KINDS = {"fact", "observation", "promise"}
_WORD = re.compile(r"[^\W_]+")
_NAME = re.compile(r"[\w][\w .-]{0,127}")
_AUDIENCE = re.compile(r"(?:project|worker):[^:\s\x00]+")
_CONTAINER = re.compile(r"^[ \t]*(?:>[ \t]*|(?:[-+*]|[0-9]{1,9}[.)])[ \t]+)")
_FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_INLINE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)|`.*$")
_HIDDEN = re.compile(r"<!--|%%|<(pre|code|script|style|textarea)(?=[\s>/])", re.IGNORECASE)
_LINK = re.compile(r"!?\[([^\[\]]*)\](?:\((?:\\.|[^()\\]|\([^()]*\))*\)|\[[^\[\]]*\])")
_WIKI = re.compile(r"!?\[\[([^\]|]+)(?:\|([^\]]*))?\]\]")
_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_TURKISH_LOWER = str.maketrans({"I": "ı", "İ": "i"})
_TURKISH_UPPER = str.maketrans({"i": "İ", "ı": "I"})
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_STOP = frozenset("""
    a an and are as at be been but by can could did do does for from had has have how in is it its
    may of on or our should the their these they this to was were what when where which who why
    will with would you your about all any into than then through use uses used
    acaba ama ancak artik asagida asiri ayni ayri ayrica az bana bazen bazi
    belki ben beni benim beri bile bir bircok biri birisi birlik biraz biz
    bizzat boyle bu buna bunca bunda bundan bunlar bunlari bunu bunun burada
    buradan butun cok cunku da daha dahil dan de defa degil demek den diye
    dolayi eger en fakat falan filan gene geregi gore goster gosterir gibi
    gosterin hala hangi hangileri hangisi hangisinde hani hatta hem henuz
    hep her herhangi herkes hic icin icinde ile ilgili ise istemek istiyorum
    iyi kadar kendi kendine kime kim kimden kimi kimler kimin ki kez kolay
    konuda konudaki konusunda hakkinda karsin mi mu nasil ne neden nedir
    nere nerede nerededir nereden nereye neler neyi neye niye nicin o olan
    olarak olacak olabilir oldugu oldugunu olmali olmak olmadan olsa olsun
    ona onda ondan onlar onu onun once ote oyle pek peki ragmen
    sana sanki sayin sebebi sence sen sende senden seni senin seklinde sey
    seyler siz size sizin sonda sonra sonrasinda soyle su sundan sunu
    tarafi tarafindan tam tekrar tum uzere var varsa veya ve veyahut ya
    yani yapiliyor yapilmak yapilir yapilmali yapabiliriz yapmaliyim
    biliyoruz biliyor biliyorum bilgi bilgileri misin misiniz yeter yine yok
    yoksa zaten
""".split())
_PLURAL = re.compile(r"(?:lar|ler)(?:imiz|iniz|umuz|unuz|im|in|i|u)?"
                     r"(?:ndan|nden|nda|nde|nin|nun|dan|den|da|de|ni|nu|ne|na|i|u|e|a)?$")
_CASE_ENDINGS = ("ndaki", "ndeki", "daki", "deki", "ndan", "nden", "yla", "yle", "dan", "den",
                 "nda", "nde", "nin", "nun", "yi", "yu", "ye", "ya", "da", "de")
_POSSESSIVE_ENDINGS = ("imiz", "iniz", "umuz", "unuz", "si", "su")


def _require(condition):
    if not condition:
        raise ValueError("Invalid retrieval input or encoder result")


def _fold(word):
    return unicodedata.normalize("NFC", word).translate(_TURKISH_LOWER).casefold().translate(_FOLD)


def _without_ending(word, endings, minimum):
    folded = word.translate(_FOLD)
    for ending in endings:
        if len(word) >= minimum + len(ending) and folded.endswith(ending):
            if not ending.startswith("y") or folded[-len(ending) - 1] in "aeiou":
                return word[:-len(ending)]
    return word


def _root(word):
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    plural = _PLURAL.search(word.translate(_FOLD), 3)
    if plural:
        word = word[:plural.start()]
    else:
        word = _without_ending(word, _CASE_ENDINGS, 3)
        word = _without_ending(word, _POSSESSIVE_ENDINGS, 3)
    if len(word) >= 5 and word[-1] in "aeıioöuü" and not word[-2].isdigit():
        vowel, word = word[-1], word[:-1]
        if word.endswith("ğ") or (word.endswith("g") and vowel == "u"):
            word = word[:-1] + "k"
        elif word.endswith(("b", "d")):
            word = word[:-1] + {"b": "p", "d": "t"}[word[-1]]
    return _without_ending(word, ("im", "um", "in", "un"), 4).translate(_FOLD)


def _terms(text):
    normalized = unicodedata.normalize("NFC", text).translate(_TURKISH_LOWER).casefold()
    return {_root(word) for word in _WORD.findall(_ISO_DATE.sub(r"\1\2\3", normalized))
            if len(word) > 1 and word.translate(_FOLD) not in _STOP}


def _strip_markup(text):
    text = _INLINE.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _WIKI.sub(lambda match: match[2] or match[1].split("#", 1)[0].rsplit("/", 1)[-1], text)
    text = re.sub(r"</?[a-zA-Z][^<>]*>|(?:^|\s)\^[\w-]+\s*$", " ", text)
    return " ".join(unescape(text.replace("|", " ").replace("*", "")).split())


def _hidden_status(line, end):
    hidden, offset = bool(end), 0
    while offset < len(line):
        if end:
            closing = line.lower().find(end, offset)
            if closing < 0:
                break
            offset, end = closing + len(end), ""
        else:
            match = _HIDDEN.search(line, offset)
            if not match:
                break
            hidden, offset = True, match.end()
            end = f"</{match[1].lower()}>" if match[1] else "-->" if match[0] == "<!--" else "%%"
    return hidden, end


def _scan(markdown):
    """Keep canonical card fences separately and preserve their physical lines."""
    _require(type(markdown) is str and len(markdown) <= notes.MAX_TEXT_CHARS and "\0" not in markdown)
    markdown.encode("utf-8")
    originals = markdown.splitlines(keepends=True)
    physical = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if physical[-1] == "":
        physical.pop()
    _require(physical == markdown.splitlines())
    masked = [""] * len(physical)
    prose = []
    first = next((i for i, line in enumerate(physical) if line.strip()), len(physical))
    start = first
    delimiter = physical[first].strip().removeprefix("\ufeff") if first < len(physical) else ""
    if delimiter in ("---", "+++"):
        closers = {"---", "..."} if delimiter == "---" else {"+++"}
        start = next((i + 1 for i in range(first + 1, len(physical)) if physical[i].strip() in closers),
                     len(physical))
    card_fence = False
    fence = hidden_end = ""
    for index in range(start, len(physical)):
        line = physical[index]
        if card_fence:
            masked[index] = line
            card_fence = line.rstrip(" \t") != "```"
            continue
        content = line
        while container := _CONTAINER.match(content):
            content = content[container.end():]
        marker = _FENCE.fullmatch(content.lstrip())
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if not hidden_end and marker and (marker[1].startswith("~") or "`" not in marker[2]):
            if line == "```cortex":
                card_fence = True
                masked[index] = line
            else:
                fence = marker[1]
            continue
        hidden, hidden_end = _hidden_status(content, hidden_end)
        if hidden:
            continue
        if content.startswith(("    ", "\t")) or re.match(r"^ {0,3}\[[^\]]+\]:", content):
            continue
        if content.strip():
            prose.append((index + 1, content.removeprefix("\ufeff")))
    return originals, prose, "\n".join(masked)


def visible_prose(markdown: str) -> list[tuple[int, str]]:
    """Return visible prose and its one-based line numbers, with card fences excluded."""
    _, prose, _ = _scan(markdown)
    return [(number, text) for number, line in prose if (text := _strip_markup(line))]


def valid_source_name(value) -> bool:
    """Accept a logical name without path separators or control characters."""
    return type(value) is str and bool(_NAME.fullmatch(value))


def snapshot_sha256(documents):
    """Fingerprint the full owner input, including exact line endings."""
    payload = json.dumps(documents, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def _documents(documents):
    _require(type(documents) is dict and all(valid_source_name(name) for name in documents))
    return {name: _scan(markdown) for name, markdown in sorted(documents.items())}


def _worker_records(records, project, grants, day):
    scopes = {"shared", project}
    eligible = {key: row for key, row in records.items() if row["scope"] in scopes and row["date"] <= day}
    blocked = eligible.keys() - grants
    chain = defaultdict(set)
    for key, row in eligible.items():
        previous = row.get("supersedes")
        if previous is None or row["kind"] == "hypothesis":
            continue
        if previous not in eligible:
            blocked.add(key)
        elif eligible[previous]["scope"] == row["scope"]:
            chain[key].add(previous)
            chain[previous].add(key)
    pending = list(blocked)
    while pending:
        newly_blocked = chain[pending.pop()] - blocked
        blocked.update(newly_blocked)
        pending.extend(newly_blocked)
    selected = {key: row for key, row in eligible.items() if key not in blocked}
    return list(decisions.visible_records(selected, "owner", day, legacy=False).values())


def validate_scope(audience, grants) -> None:
    """Validate one audience and its optional explicit worker grants."""
    _require(type(audience) is str and (audience in ("owner", "shared") or _AUDIENCE.fullmatch(audience)))
    _require(type(grants) in (list, tuple) and all(type(key) is str for key in grants))
    _require((audience.startswith("worker:") or not grants) and len(set(grants)) == len(grants))
    for key in grants:
        decisions.identifier(key)


def _snapshot(documents, as_of, audience, grants):
    decisions.day(as_of)
    validate_scope(audience, grants)
    worker = audience.startswith("worker:")
    records, positions = {}, {}
    for source, (_, _, masked) in documents.items():
        for number, row in notes.parse_numbered(masked, source, allow_projects=True):
            decisions.validate(row, scoped=True)
            key = row["id"]
            _require(key not in records)
            records[key], positions[key] = row, (source, number)
    if worker:
        project = "project:" + audience.split(":", 1)[1]
        visible = _worker_records(records, project, set(grants), as_of)
    else:
        visible = list(records.values())
    view = decisions.snapshot({"version": 1, "scope": "owner" if worker else audience, "query": "",
                               "as_of": as_of, "records": visible})
    return view, {key: positions[key] for key in view.records}


def record_snapshot(documents, as_of, *, audience="owner", grants=()):
    """Return the scoped decision snapshot and physical positions of its records."""
    return _snapshot(_documents(documents), as_of, audience, grants)


def _passages(documents):
    for source, (_, prose, _) in documents.items():
        headings, pending = [], []
        previous = size = 0

        def passage():
            heading = " / ".join(item[2] for item in headings)[-200:]
            text = "\n".join(filter(None, (heading, *(item[1] for item in pending))))
            numbers = list(dict.fromkeys(item[0] for item in pending + headings[-1:]))
            return text, [(source, number) for number in numbers]

        for index, (number, line) in enumerate(prose):
            if number <= previous:
                continue
            matched = _HEADING.fullmatch(line)
            underlined = (index + 1 < len(prose) and prose[index + 1][0] == number + 1
                          and _UNDERLINE.fullmatch(prose[index + 1][1]))
            title = _strip_markup((matched[2] or "").rstrip(" #") if matched else line)
            if matched or (underlined and title and not _UNDERLINE.fullmatch(line)):
                if pending:
                    yield passage()
                    pending, size = [], 0
                level = len(matched[1]) if matched else 1 if underlined[1].startswith("=") else 2
                headings = [heading for heading in headings if heading[1] < level]
                if any(char.isalnum() for char in title):
                    headings.append((number, level, title))
                    yield passage()
                previous = number + int(not matched and bool(underlined))
            elif any(char.isalnum() for char in title):
                for offset in range(0, len(title), 1000):
                    part = title[offset:offset + 1000]
                    if pending and (number != previous + 1 or len(pending) == 4 or size + len(part) > 1000):
                        yield passage()
                        pending, size = [], 0
                    pending.append((number, part))
                    previous = number
                    size += len(part) + 1
        if pending:
            yield passage()


def _restore(query, passages):
    forms = defaultdict(set)
    for text, _ in passages:
        for word in _WORD.findall(text):
            if word.isalpha():
                forms[_fold(word)].add(word.lower())

    def replace(match):
        word = match[0]
        choices = forms.get(word.lower(), ())
        if not word.isascii() or not word.isalpha() or len(choices) != 1:
            return word
        restored = next(iter(choices))
        if restored.isascii():
            return word
        if word.isupper():
            return restored.translate(_TURKISH_UPPER).upper()
        return restored[0].translate(_TURKISH_UPPER).upper() + restored[1:] if word.istitle() else restored

    return re.sub(r"(?<![\w./@-])[^\W_]+(?![\w./@-])", replace, query)


def _vectors(encoder, texts, prefix):
    invalid_containers = (str, bytes, bytearray, Mapping, Set)
    expected_count = len(texts)
    try:
        result = []
        rows = encoder.encode(texts, prefix)
        _require(not isinstance(rows, invalid_containers))
        for row in rows:
            _require(len(result) < expected_count and not isinstance(row, invalid_containers))
            values = tuple(row)
            _require(all(isinstance(value, Real) and not isinstance(value, bool) for value in values))
            vector = tuple(map(float, values))
            length = hypot(*vector)
            _require(vector and isfinite(length) and length > 0)
            _require(not result or len(vector) == len(result[0]))
            result.append(tuple(value / length for value in vector))
        _require(len(result) == expected_count)
        return result
    except Exception:
        raise ValueError("Invalid encoder vectors") from None


def _semantic(texts, query, encoder, threshold):
    if not texts:
        return []
    passages = _vectors(encoder, texts, "passage: ")
    incoming, = _vectors(encoder, [query], "query: ")
    _require(len(incoming) == len(passages[0]))
    if threshold == 1.0:
        # Rounding can put identical vectors below 1 or nearly identical vectors at 1.
        return [index for index, passage in enumerate(passages) if passage == incoming]
    scores = [max(-1, min(1, fsum(a * b for a, b in zip(passage, incoming, strict=True)))) for passage in passages]
    return [index for index in sorted(range(len(scores)), key=lambda i: -scores[i]) if scores[index] >= threshold]


def _lexical(texts, query, *, minimum=1, alpha=False):
    terms = _terms(query)
    if alpha:
        terms = {term for term in terms if term.isalpha()}
    ranked = []
    for index, text in enumerate(texts):
        present = _terms(text)
        if alpha:
            present = {term for term in present if term.isalpha()}
        overlap = len(terms & present)
        if overlap >= minimum:
            ranked.append((-overlap / len(present), -overlap, index) if alpha else (-overlap, -overlap / len(present), index))
    return [row[2] for row in sorted(ranked)]


def _source_rows(documents, passages, query, encoder, threshold):
    texts = [text for text, _ in passages]
    if encoder is None:
        ranked = _lexical(texts, query)
    else:
        ranked = _semantic(texts, _restore(query, passages), encoder, threshold)
    picked, length = [], 0
    first_oversized = None
    for source, number in dict.fromkeys(ref for index in ranked for ref in passages[index][1]):
        size = len(documents[source][0][number - 1])
        if size > MAX_CHARS and first_oversized is None:
            first_oversized = {"source": source, "line": number}
        if length + size <= MAX_CHARS:
            picked.append({"source": source, "line": number, "source_rank": len(picked) + 1, "card_rank": None})
            length += size
            if len(picked) == MAX_LINES:
                break
    return picked, first_oversized


def _card_rows(view, positions, groups, query, encoder, threshold):
    def rank(keys):
        texts = ["\n".join(view.records[key].get(field, "") for field in CARD_FIELDS).strip() for key in keys]
        semantic = _semantic(texts, query, encoder, threshold) if encoder is not None else []
        lexical = [] if semantic else _lexical(texts, query, minimum=2, alpha=True)
        return [positions[keys[index]] for index in semantic or lexical]

    selected = rank(groups[0])[:MAX_CARDS]
    if len(selected) < MAX_CARDS:
        selected += rank(groups[1])[:MAX_CARDS - len(selected)]
    return selected


def run(data: dict, *, encoder=None, threshold=None, provider_config=None, trust_provider_code=False,
        allow_provider_network=False, trust_local_model_code=False) -> dict:
    """Search caller-authorized documents and return candidate locations without document text."""
    if type(data) is dict and "ranking" in data:
        from . import ranking
        return ranking.run(data, encoder=encoder, threshold=threshold, provider_config=provider_config,
                           trust_provider_code=trust_provider_code, allow_provider_network=allow_provider_network,
                           trust_local_model_code=trust_local_model_code)
    required = {"documents", "query", "as_of"}
    optional = {"audience", "grants", "pin_snapshot", "max_document_chars", "max_encoder_texts"}
    _require(type(data) is dict and required <= data.keys() <= required | optional)
    pin = data.get("pin_snapshot", False)
    _require(type(pin) is bool and (not pin or data.get("audience", "owner") == "owner"))
    for field in ("max_document_chars", "max_encoder_texts"):
        if field in data:
            _require(type(data[field]) is int and data[field] >= 0)
    if "max_document_chars" in data:
        raw = data["documents"]
        _require(type(raw) is dict and all(type(body) is str for body in raw.values()))
        if sum(map(len, raw.values())) > data["max_document_chars"]:
            raise ValueError("Exceeded max_document_chars")
    query = data["query"]
    _require(type(query) is str and 0 < len(query) <= 512 and query.strip() and "\0" not in query)
    query.encode("utf-8")
    documents = _documents(data["documents"])
    view, positions = _snapshot(documents, data["as_of"], data.get("audience", "owner"), data.get("grants", ()))
    digest = snapshot_sha256(data["documents"]) if pin else None
    passages = list(_passages(documents))
    groups = [[key for key in sorted(view.alerts) if view.records[key]["kind"] in kinds]
              for kinds in ({"decision"}, EXTRA_KINDS)]
    if "max_encoder_texts" in data and (encoder is not None or provider_config is not None):
        # Reserve each possible batch and its query before initializing a provider.
        count = sum(len(batch) + 1 for batch in (passages, *groups) if batch)
        if count > data["max_encoder_texts"]:
            raise ValueError("Exceeded max_encoder_texts")
    permissions = (trust_provider_code, allow_provider_network, trust_local_model_code)
    _require(all(type(flag) is bool for flag in permissions))
    if provider_config is not None:
        _require(encoder is None and threshold is None)
        encoder, threshold = providers.create(provider_config, trust_provider_code=trust_provider_code,
                                              allow_provider_network=allow_provider_network,
                                              trust_local_model_code=trust_local_model_code)
    else:
        _require(not any(permissions) and (threshold is None or encoder is not None))
        threshold = THRESHOLD if threshold is None else providers.validate_threshold(threshold)
    sources, first_oversized = _source_rows(documents, passages, query, encoder, threshold)
    locations = {(row["source"], row["line"]): row for row in sources}
    for rank, (source, line) in enumerate(_card_rows(view, positions, groups, query, encoder, threshold), 1):
        row = locations.setdefault((source, line), {"source": source, "line": line, "source_rank": None,
                                                    "card_rank": None})
        row["card_rank"] = rank
    result = {"action": "inspect_sources" if locations else "no_evidence", "locations": list(locations.values())}
    if pin:
        result["snapshot_sha256"] = digest
    if first_oversized is not None:
        result["first_oversized_source"] = first_oversized
    return result
