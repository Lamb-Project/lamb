"""Literal, normalized Creator search across real SQLite values."""
import sqlite3
import unittest

from lamb import list_query


def matching(db, query, columns=("name", "extra")):
    where, params = ["tenant=?"], [1]
    list_query.search_terms(db, columns, query, where, params)
    sql = "SELECT rowid FROM records WHERE " + " AND ".join(where) + " ORDER BY rowid"
    return [row[0] for row in db.execute(sql, params)]


class CreatorSearch(unittest.TestCase):
    def database(self, *rows):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE records(tenant INTEGER, name, extra)")
        db.executemany("INSERT INTO records VALUES (1, ?, ?)", rows)
        db.execute("INSERT INTO records VALUES (2,'Topic 00001','Topic 00002')")
        return db

    def test_matches_the_existing_fold_even_with_combining_characters(self):
        rows = [("Café", "a"), ("Cafe\u0301", "JOURNAL"), ("Straße", None),
                ("ΟΣ", "Μάθημα"), ("ſlow", "Índex"), (None, "EXAM"),
                ("🙂 %_ file", "e\u0301"), ("a\x00B", "x"), ("Topic 00001", "z")]
        db = self.database(*rows)
        for query in ("CAFE", " CAFÉ", "cafe\u0301", "SLOW", "exam", "Topic", "%_",
                      "straße", "ss", "ος", "ΜΆΘΗΜΑ", "ÍNDEX", "😀", "🙂", "é", "   "):
            with self.subTest(query=query):
                term = list_query.folded(query).strip()
                expected = [n for n, row in enumerate(rows, start=1)
                            if any(term in list_query.folded(value) for value in row)]
                self.assertEqual(matching(db, query), expected)

    def test_embedded_nul_uses_the_original_sqlite_comparison(self):
        db = self.database(("a\x00B", "x"), ("café", None))
        db.create_function("reference_fold", 1, list_query.folded)
        for word in ("\x00b", "a", "b"):
            original = db.execute(
                "SELECT rowid FROM records WHERE tenant=1 AND instr(reference_fold(name),?)>0",
                (word,)
            ).fetchall()
            self.assertEqual(matching(db, word, ("name",)), [r[0] for r in original])

    def test_rubric_metadata_may_be_non_text_json(self):
        rows = [('{"k":0}', None), ('{"k":"0"}', None), ('{"k":101}', None),
                ('{"k":"FÍSICA"}', None), ('{}', None), ('{"k":"RATE%_"}', None)]
        db = self.database(*rows)
        columns = ("json_extract(name, '$.k')",)
        self.assertEqual(matching(db, "0", columns), [2, 3])
        self.assertEqual(matching(db, "fi\u0301sica", columns), [4])
        self.assertEqual(matching(db, "%_", columns), [6])
        self.assertEqual(matching(db, "%' or 1=1 --", columns), [])


if __name__ == "__main__":
    unittest.main()
