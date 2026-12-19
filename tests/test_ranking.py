"""Public contract for explicit, bounded ranking."""
import json
import unittest

from genesis_cortex import run


def record(key, text, **fields):
    return dict(dict(id=key, text=text, date="2026-01-01", scope="shared", kind="decision",
                     reason="test"), **fields)


def note(*rows):
    return "```cortex\n" + "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows) + "```\n"


def request(body, query="pompa", **options):
    return dict(dict(documents={"a": body}, today="2026-02-01", query=query, audience="shared",
                     access={"a": ["shared", "owner"]}, ranking="lexical"), **options)


class Encoder:
    def __init__(self, match=True):
        self.inputs = []
        self.match = match

    def encode(self, texts, prefix):
        self.inputs.extend(texts)
        return [[1, 0] if self.match or prefix == "query: " else [0, 1] for text in texts]


class Ranking(unittest.TestCase):
    def test_visibility(self):
        encoder = Encoder()
        body = note(record("x", "pompa"), record("y", "gizli", scope="owner"),
                    record("z", "sonra", date="2027-01-01"))
        data = request(body, ranking="semantic")
        expected = run("search", data, encoder=encoder)
        data["documents"]["hidden"] = "```cortex\ninvalid"
        self.assertEqual(run("search", data, encoder=encoder), expected)
        self.assertEqual(len(expected["locations"]), 1)
        self.assertNotIn("snapshot_sha256", expected)
        self.assertNotRegex(str(encoder.inputs), "gizli|sonra|invalid")

    def test_history(self):
        body = note(record("a", "pompa"), record("b", "valf", supersedes="a", date="2026-01-05"))
        data = request(body + "pompa 17")
        card, = run("context", data)["cards"]
        self.assertEqual((card["id"], card["history"][0]["id"]), ("b", "a"))
        data.update(as_of="2026-01-03")
        result = run("context", data)
        self.assertEqual(result["cards"][0]["id"], "a")
        self.assertNotIn("valf", str(result))
        self.assertFalse(result["candidates"])
        self.assertEqual(len(run("search", data)["locations"]), 1)
        data.update(prose_dates={"a": data["as_of"]})
        self.assertEqual(len(run("search", data)["locations"]), 2)

    def test_binding(self):
        for audience in ("shared", "owner"):
            data = request("pompa 17\nother 17", audience=audience)
            result = run("search", data)
            check = dict(request=data, result=result, claims=[dict(source="a", line=1, quote="pompa")])
            self.assertEqual(run("verify", check)["status"], "quote_verified")
            for change in (dict(documents={"a": "pompa 18"}), dict(documents={}), dict(access={})):
                self.assertEqual(run("verify", dict(check, request=dict(data, **change)))["status"], "review")
            result["locations"][0]["line"] = 2
            self.assertEqual(run("verify", check)["status"], "review")

    def test_bound(self):
        body = note(*(record(str(i), "pompa", **({"supersedes": str(i-1)} if i else {}))
                      for i in range(60)), *(record("n"+str(i), "pompa") for i in range(5)))
        data = request(body + "pompa\n"*60)
        result = run("context", data)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["cards"]), 3)
        lines = run("search", data)["locations"]
        self.assertLessEqual(len(lines), 40)
        self.assertLessEqual(sum(len(data["documents"]["a"].splitlines(True)[r["line"]-1]) for r in lines), 5000)
        self.assertEqual([r["line"] for r in lines if r["card_rank"]],
                         [r["line"] for r in result["cards"]])

    def test_modes(self):
        data = request(note(record("a", "sulama pompası")))
        for mode in ("lexical", "trigram", "fallback", "hybrid", "semantic"):
            provider = {} if mode in ("lexical", "trigram") else {"encoder": Encoder(False)}
            card = run("context", dict(data, ranking=mode), **provider)["cards"]
            self.assertEqual(len(card), int(mode != "semantic"))
        for query in ("a", "pom", "nasıl"):
            self.assertFalse(run("context", dict(data, query=query))["cards"])

    def test_terms(self):
        body = note(record("a", "vana açık"), record("b", "vana açık değil"),
                    record("c", "su 2 kg"), record("d", "su 12 kg"),
                    record("e", "vanayı açmayın"), record("f", "vanayı açın"))
        for query, key in (("vana açık değil", "b"), ("vana açık", "a"),
                           ("2 kg", "c"), ("vanayı açmayın", "e")):
            cards = run("context", request(body, query))["cards"]
            self.assertEqual([r["id"] for r in cards], [key])

    def test_turkish_ordinal_spellings(self):
        spellings = ((1, "birincisine"), (2, "ikinciyi"), (3, "üçüncü"),
                     (3, "üçüncüsünde"), (4, "dördüncünün"), (5, "beşinciden"),
                     (6, "altıncıya"), (7, "yedincisi"), (8, "sekizincide"),
                     (9, "dokuzuncuyu"), (10, "onuncular"))
        for number, spelling in spellings:
            other = number % 10 + 1
            for query, target in ((f"{number}. revizyon", f"{spelling} revizyon"),
                                  (f"{spelling} revizyon", f"{number}. revizyon")):
                body = note(record("yes", target), record("no", f"{other}. revizyon"))
                with self.subTest(query=query, target=target):
                    cards = run("context", request(body, query))["cards"]
                    self.assertEqual([c["id"] for c in cards], ["yes"])

    def test_ordinal_quantity_boundaries(self):
        for mode in ("lexical", "trigram", "fallback", "hybrid", "semantic"):
            provider = {"encoder": Encoder()} if mode in ("hybrid", "semantic") else {}
            for query, text in (("3. revizyon", "3 revizyon"),
                                ("üçüncü revizyon", "4. revizyon"),
                                ("üçüncü revizyon", "dördüncü revizyon"),
                                ("3. revizyon", "13. revizyon"),
                                ("13. revizyon", "üçüncü revizyon"),
                                ("3. revizyon", "on üçüncü revizyon"),
                                ("on üçüncü revizyon", "3. revizyon"),
                                ("3. revizyon", "yüz on üçüncü revizyon"),
                                ("3. revizyon", "revizyon sayısı 3."),
                                ("üçüncü revizyon", "Revizyon sayısı 3. Fiyat sabit."),
                                ("3. revizyon", "revizyon 3,5"),
                                ("3. revizyon", "revizyon 3.5"),
                                ("3. revizyon", "revizyon 3.000"),
                                ("3. revizyon", "revizyon 3. Mayıs 2026"),
                                ("3. revizyon", "revizyon 03.03.2026"),
                                ("3. revizyon", "revizyon 03.04.2026"),
                                ("3. revizyon", "revizyon 3 kg"),
                                ("3 kg yük", "3. yük kg"),
                                ("3 revizyon", "3. revizyon"),
                                ("3 revizyon", "üçüncü revizyon"),
                                ("11 revizyon", "11'inci revizyon"),
                                ("11'inci revizyon", "11 revizyon")):
                with self.subTest(mode=mode, query=query, text=text):
                    data = request(note(record("wrong", text)), query, ranking=mode)
                    self.assertFalse(run("context", data, **provider)["cards"])

    def test_ordinal_apostrophe_and_prose(self):
        for query, text in (("3'üncü revizyon", "üçüncü revizyon"),
                            ("üçüncü revizyon", "3’üncüsünde revizyon"),
                            ("3. Revizyon", "üçüncü revizyon"),
                            ("11. revizyon", "Projenin 11'inci revizyonu"),
                            ("11'inci revizyon", "Projenin 11. revizyonu"),
                            ("3. revizyon", "Projenin üçüncü revizyonu hazır."),
                            ("üçüncü revizyon", "Projenin 3. revizyonu hazır.")):
            with self.subTest(query=query, text=text):
                self.assertTrue(run("context", request(text, query))["candidates"])

    def test_revision_number_labels(self):
        pairs = (("rev 4", "Projenin 4. revizyonunda paket hazır."),
                 ("rev 4, teslim", "4. revizyon teslim"),
                 ("4. revizyon teslim", "rev 4, teslim"),
                 ("revizyon 4", "dördüncü revizyon"),
                 ("4. revizyon", "rev 4"),
                 ("dördüncü revizyon", "revizyon 4"),
                 ("revizyon 4.", "dördüncü revizyon"),
                 ("sürüm 4", "dördüncü sürüm"),
                 ("4. sürüm", "sürüm 4"),
                 ("üçüncü revizyon", "Proje 3. Revizyon"),
                 ("Proje 3. Revizyon", "üçüncü revizyon"),
                 ("3 revizyon", "Revizyon sayısı 3. Fiyat sabit."))
        for mode in ("lexical", "trigram", "fallback", "hybrid", "semantic"):
            provider = {"encoder": Encoder()} if mode in ("hybrid", "semantic") else {}
            for query, text in pairs:
                with self.subTest(mode=mode, query=query, text=text):
                    data = request(note(record("correct", text)), query, ranking=mode)
                    self.assertEqual([c["id"] for c in run("context", data, **provider)["cards"]],
                                     ["correct"])
            for query, text in (("rev 4", "4 revizyon"),
                                ("rev 4", "Revizyon sayısı 4. Fiyat sabit."),
                                ("rev 4", "Proje 5. Revizyon"),
                                ("rev 4", "revizyon 4.2"),
                                ("rev 4", "revizyon 4,2"),
                                ("rev 4", "rev 4,2 teslim"),
                                ("rev 4", "revizyon 4 kg"),
                                ("rev 4", "revizyon 4 saat"),
                                ("rev 4", "revizyon 4 euro"),
                                ("rev 4", "revizyon 4 adet"),
                                ("rev 4", "revizyon 4 Mayıs"),
                                ("3 revizyon", "revizyon 3"),
                                ("3 revizyon", "Proje 3. Revizyon")):
                with self.subTest(mode=mode, query=query, text=text):
                    data = request(note(record("wrong", text)), query, ranking=mode)
                    self.assertFalse(run("context", data, **provider)["cards"])

    def test_review(self):
        body = note(record("x", "pompa", conflicts=["y"]), record("y", "valf"))
        self.assertEqual(run("context", request(body))["status"], "review")

    def test_invalid(self):
        for field in ("audience", "access", "today"):
            data = request("pompa")
            del data[field]
            with self.assertRaises(ValueError):
                run("search", data)
        for options in (dict(access={"a": "owner"}), dict(as_of="2027-01-01"),
                        dict(ranking="semantic"), dict(ranking=[]), dict(query=" ")):
            with self.assertRaises(ValueError):
                run("context", request("pompa", **options))

    def test_lexical_variants(self):
        body = note(record("x", "Sulama pompası için K7 filtresi"))
        for query in ("sulama pompalarını", "K7", "pompaların"):
            self.assertEqual(run("context", request(body, query))["cards"][0]["id"], "x")
        data = request(note(record("y", "akvaryum")), "akvarium", ranking="trigram")
        self.assertTrue(run("context", data)["cards"])

    def test_worker_chain(self):
        body = note(record("old", "pompa"), record("new", "filtre", supersedes="old"),
                    record("other", "pompa", scope="project:q"))
        data = request(body, audience="worker:p", access={"a": ["worker:p"]}, grants=["old", "other"])
        self.assertFalse(run("context", data)["cards"])
        data["grants"].append("new")
        self.assertEqual([c["id"] for c in run("context", data)["cards"]], ["new"])

    def test_no_doubled_evidence(self):
        body = note(record("x", "pompa", conflicts=["z"]), record("y", "pompa", conflicts=["z"]),
                    record("z", "valf"))
        result = run("context", request(body))
        self.assertEqual(sum(len(c["evidence"]) for c in result["cards"]), 1)

    def test_no_future_branch(self):
        body = note(record("a", "pompa"), record("b", "vana", supersedes="a"),
                    record("c", "gizli", supersedes="a", date="2027-01-01"))
        self.assertEqual(run("context", request(body))["cards"][0]["id"], "b")
        with self.assertRaises(ValueError):
            run("context", request(body, today="2027-01-01"))

    def test_raw_binding(self):
        data = request("pompa [17](abc)")
        result = run("search", data)
        data.update(documents={"a": "pompa [17](xyz)"})
        self.assertEqual(run("verify", dict(request=data, result=result,
                         claims=[dict(source="a", line=1, quote="pompa")]))["status"], "review")

    def test_provider_limits(self):
        encoder = Encoder()
        with self.assertRaises(ValueError):
            run("context", request(note(record("x", "pompa")), ranking="hybrid", max_encoder_texts=1),
                encoder=encoder)
        self.assertFalse(encoder.inputs)

    def test_yes_no(self):
        body = note(record("x", "Kampanya uzatılmayacak."))
        self.assertTrue(run("context", request(body, "Kampanya uzatılacak mı?"))["cards"])
        self.assertFalse(run("context", request(body, "Kampanya uzatılacak"))["cards"])
        body = note(record("x", "Modül devre dışı"), record("y", "Modül devrede"))
        self.assertEqual([c["id"] for c in run("context", request(body, "modül devre dışı"))["cards"]], ["x"])

    def test_explicit_truncation(self):
        result = run("search", request("pompa " * 1000))
        self.assertEqual(result["action"], "review")
        self.assertTrue(result["truncated"])

    def test_hidden_fields(self):
        hidden = dict(scope="owner", secret="invalid")
        data = request(note(record("x", "pompa"), hidden))
        self.assertEqual(run("search", data), run("search", request(note(record("x", "pompa")))))

    def test_filtered_reference_quote(self):
        data = request(note(record("x", "pompa", links=["secret"]), record("secret", "bad", scope="owner")))
        result = run("search", data)
        self.assertEqual(run("verify", dict(request=data, result=result,
                         claims=[dict(source="a", line=2, quote="secret")]))["status"], "review")

    def test_projected_budget(self):
        for target in ("secret", "x"*4900):
            body = note(record("x", "pompa", links=[target]), record("secret", "bad", scope="owner"))
            data = request(body, access={"secret.md": ["shared"]}, documents={"secret.md": body},
                           max_document_chars=200)
            result = run("search", data)
            self.assertEqual(result["action"], "inspect_sources")
            self.assertEqual(run("verify", dict(request=data, result=result,
                             claims=[dict(source="secret.md", line=2, quote="secret")]))["status"], "review")

    def test_time_unit(self):
        body = note(record("x", "Kule limiti 20 kg", links=["future"]),
                    record("future", "sunum", date="2027-01-01"))
        data = request(body, "10 Ocak günü kule limiti ne kadardı?", as_of="2026-01-10", audience="owner")
        result = run("search", data)
        self.assertEqual(result["action"], "inspect_sources")
        self.assertEqual(run("verify", dict(request=data, result=result,
                         claims=[dict(source="a", line=2, quote="future")]))["status"], "review")
        self.assertFalse(run("context", request(body, "Kule limiti 20 ton"))["cards"])
        self.assertTrue(run("context", request(note(record("x", "Kule limiti 20 kg değil")),
                                               "Kule limiti ne kadar?"))["cards"])

    def test_invisible_worker_field(self):
        data = request(note(record("x", "pompa")), access={"a":["worker:p"]}, audience="worker:p",
                       grants=["x"])
        expected = run("search", data)
        data["documents"]["a"] = note(record("x", "pompa"), record("other", "invalid", kind=[]))
        self.assertEqual(run("search", data), expected)

    def test_literal_escape(self):
        for ascii_only, status in ((True, "review"), (False, "quote_verified")):
            results = []
            for edge in ({}, dict(links=[]), dict(links=["secret"]), dict(conflicts=["secret"]),
                         dict(revisit=["secret"]), dict(supersedes="secret")):
                line = json.dumps(record("x", "pompa üç kg", **edge), ensure_ascii=ascii_only)
                body = note(record("secret", "bad", scope="owner"))
                data = request(body.replace("```cortex\n", "```cortex\n" + line + "\n"))
                result = run("search", data)
                results.append(result)
                check = dict(request=data, result=result, claims=[dict(source="a", line=2, quote="üç")])
                self.assertEqual(run("verify", check)["status"], status)
            self.assertTrue(all(row == results[0] for row in results))

    def test_neutral_question_keeps_unrelated_negation(self):
        body = note(record("x", "Çalışma alanı sessiz değil. " + "Açıklama. " * 45
                           + "Malzeme dolabı kuzey koridorunda."))
        for word in ("nerede", "nerededir", "hangi odada", "nasıl düzenleniyor"):
            with self.subTest(word=word):
                result = run("context", request(body, "Malzeme dolabı " + word + "?"))
                self.assertEqual([row["id"] for row in result["cards"]], ["x"])
        body = note(record("x", "Kapı açık"), record("y", "Kapı açık değil"))
        for phrase, expected in (("Kapı açık", "x"), ("Kapı açık değil", "y"),
                                 ("Hangi kapı açık değil?", "y")):
            cards = run("context", request(body, phrase))["cards"]
            self.assertEqual([row["id"] for row in cards], [expected])

    def test_personal_question_particles(self):
        for phrase, v in (("Hazır", "ı"), ("Ekipte", "i"), ("Uygun", "u"), ("Gönüllü", "ü")):
            body = note(record("yes", phrase), record("no", phrase + " değil"))
            particles = ("", f"d{v}r", f"yd{v}", f"y{v}m", f"y{v}z", f"s{v}n", f"s{v}n{v}z",
                         f"yd{v}m", f"yd{v}k", f"yd{v}n", f"yd{v}n{v}z")
            for ending in particles:
                query = f"{phrase} m{v}{ending}?"
                with self.subTest(query=query):
                    cards = run("context", request(body, query))["cards"]
                    self.assertEqual({card["id"] for card in cards}, {"yes", "no"})

    def test_polarity_without_question_particle(self):
        for phrase in ("Daire açık", "Müzik başladı", "Müdürlük açık", "Mısır hazır", "Misyon belli"):
            body = note(record("yes", phrase), record("no", phrase + " değil"))
            for ending, expected in (("", "yes"), (" değil", "no")):
                with self.subTest(query=phrase + ending):
                    cards = run("context", request(body, phrase + ending))["cards"]
                    self.assertEqual([card["id"] for card in cards], [expected])
        body = note(record("x", "Müdür yardımcısı"), record("y", "Bakım yardımcısı"))
        for query in ("müdür", "müdür yardımcısı"):
            self.assertEqual([c["id"] for c in run("context", request(body, query))["cards"]], ["x"])

    def test_explicit_negative_question(self):
        body = note(record("yes", "Nöbet ekibinde"), record("no", "Nöbet ekibinde değil"))
        for ending in ("miyiz", "miydiniz", "misin", "misiniz"):
            with self.subTest(ending=ending):
                cards = run("context", request(body, "Nöbet ekibinde değil " + ending + "?"))["cards"]
                self.assertEqual({card["id"] for card in cards}, {"yes", "no"})

    def test_polarity_survives_verb_removal(self):
        body = note(record("yes", "Her sabah cam sürahileri dolduruyoruz."),
                    record("no", "Her sabah cam sürahileri doldurmuyoruz."))
        for verb, expected in (("doldurmuyoruz.", {"no"}), ("dolduruyoruz.", {"yes"}),
                               ("doldurmuyorduk.", {"no"}), ("doldurmuyor muyuz?", {"yes", "no"})):
            with self.subTest(verb=verb):
                query = "Her sabah cam sürahileri " + verb
                cards = run("context", request(body, query))["cards"]
                self.assertEqual({card["id"] for card in cards}, expected)

    def test_noun_and_final_particle(self):
        body = note(record("yes", "Müdür yardımcısı görevde"),
                    record("no", "Müdür yardımcısı görevde değil"))
        for query, expected in (("Müdür yardımcısı görevde", {"yes"}),
                                ("Müdür yardımcısı görevde değil", {"no"}),
                                ("Müdür yardımcısı görevde mi?", {"yes", "no"})):
            with self.subTest(query=query):
                cards = run("context", request(body, query))["cards"]
                self.assertEqual({card["id"] for card in cards}, expected)
        body = note(record("x", "Genel müdür hazır"), record("y", "Genel bakış"))
        self.assertEqual([c["id"] for c in run("context", request(body, "Genel müdür"))["cards"]], ["x"])
        body = note(record("yes", "Uygun"), record("no", "Uygun değil"))
        for query in ("uygun mudur", "Uygun mudur?"):
            with self.subTest(query=query):
                cards = run("context", request(body, query))["cards"]
                self.assertEqual({card["id"] for card in cards}, {"yes", "no"})
