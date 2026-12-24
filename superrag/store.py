"""Everything the app remembers, in two SQLite files inside the data folder."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

import numpy as np

from . import paths
from .text import search_terms

_SCHEMA = """
CREATE TABLE IF NOT EXISTS collections(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY, collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  name TEXT NOT NULL, stored TEXT NOT NULL, sha TEXT, size INTEGER, status TEXT DEFAULT 'queued',
  progress REAL DEFAULT 0, error TEXT DEFAULT '', warnings TEXT DEFAULT '', pages INTEGER DEFAULT 0,
  chunks INTEGER DEFAULT 0, lang TEXT DEFAULT '', enabled INTEGER DEFAULT 1, added REAL);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, seq INTEGER,
  text TEXT, context TEXT, place TEXT, kind TEXT, page INTEGER, ocr INTEGER, lang TEXT, sig TEXT, vec BLOB);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id, seq);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(terms, tokenize="unicode61 remove_diacritics 0 tokenchars '-./'");
CREATE TABLE IF NOT EXISTS sheets(
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  tname TEXT, title TEXT, place TEXT, columns TEXT, nrows INTEGER);
CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, title TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT, text TEXT, extra TEXT DEFAULT '{}', feedback INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS pairs(
  id INTEGER PRIMARY KEY, question TEXT, answer TEXT, passage TEXT, context TEXT, doc_id INTEGER, chunk_id INTEGER,
  origin TEXT, approved INTEGER DEFAULT 1, created REAL);
"""


class Store:
    def __init__(self):
        paths.ensure()
        self.lock = threading.RLock()
        self.db = sqlite3.connect(paths.DB, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;" + _SCHEMA)
        self.tdb = sqlite3.connect(paths.TABLES_DB, check_same_thread=False)
        self.tdb.execute("PRAGMA journal_mode=WAL")
        self._index = None
        with self.tx():
            if not self.one("SELECT 1 FROM collections"):
                self.db.execute("INSERT INTO collections(name,created) VALUES('General',?)", (time.time(),))
            # Work that was interrupted when the app closed starts again.
            self.db.execute("UPDATE documents SET status='queued', progress=0 WHERE status IN ('reading','indexing')")

    @contextmanager
    def tx(self):
        with self.lock:
            try:
                yield self.db
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def all(self, sql, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql, args=()) -> dict | None:
        with self.lock:
            r = self.db.execute(sql, args).fetchone()
            return dict(r) if r else None

    def run(self, sql, args=()) -> int:
        with self.tx() as db:
            return db.execute(sql, args).lastrowid

    # -- documents --------------------------------------------------------
    def set_doc(self, doc_id: int, **kw):
        cols = ", ".join(f"{k}=?" for k in kw)
        self.run(f"UPDATE documents SET {cols} WHERE id=?", (*kw.values(), doc_id))

    def clear_doc(self, doc_id: int):
        with self.tx() as db:
            db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE doc_id=?)", (doc_id,))
            db.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
            names = [r[0] for r in db.execute("SELECT tname FROM sheets WHERE doc_id=?", (doc_id,))]
            db.execute("DELETE FROM sheets WHERE doc_id=?", (doc_id,))
        with self.lock:
            for n in names:
                self.tdb.execute(f'DROP TABLE IF EXISTS "{n}"')
            self.tdb.commit()
            self._index = None

    def delete_doc(self, doc_id: int) -> str | None:
        d = self.one("SELECT stored FROM documents WHERE id=?", (doc_id,))
        if not d:
            return None
        self.clear_doc(doc_id)
        self.run("DELETE FROM documents WHERE id=?", (doc_id,))
        return d["stored"]

    def add_chunks(self, doc_id: int, chunks, vecs: np.ndarray, sig: str, langs: list[str]):
        terms = [" ".join(search_terms(c.context + "\n" + c.text)) for c in chunks]
        with self.tx() as db:
            for i, c in enumerate(chunks):
                rid = db.execute(
                    "INSERT INTO chunks(doc_id,seq,text,context,place,kind,page,ocr,lang,sig,vec) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, i, c.text, c.context, c.where, c.kind, c.page, int(c.ocr), langs[i], sig,
                     vecs[i].astype(np.float16).tobytes())).lastrowid
                db.execute("INSERT INTO words(rowid,terms) VALUES(?,?)", (rid, terms[i]))
        self._index = None

    def set_vectors(self, ids: list[int], vecs: np.ndarray, sig: str):
        with self.tx() as db:
            db.executemany("UPDATE chunks SET vec=?, sig=? WHERE id=?",
                           [(v.astype(np.float16).tobytes(), sig, i) for i, v in zip(ids, vecs)])
        self._index = None

    # -- search -----------------------------------------------------------
    def _vectors(self, sig: str):
        with self.lock:
            if self._index is None or self._index[0] != sig:
                rows = self.db.execute(
                    "SELECT id, doc_id, vec FROM chunks WHERE sig=? AND doc_id IN (SELECT id FROM documents WHERE status='ready') ORDER BY id",
                    (sig,)).fetchall()
                if rows:
                    dim = len(rows[0]["vec"]) // 2
                    mat = np.empty((len(rows), dim), dtype=np.float32)
                    for i, r in enumerate(rows):
                        mat[i] = np.frombuffer(r["vec"], dtype=np.float16)
                else:
                    mat = np.empty((0, 1), dtype=np.float32)
                self._index = (sig, np.array([r["id"] for r in rows], dtype=np.int64),
                               np.array([r["doc_id"] for r in rows], dtype=np.int64), mat)
            return self._index[1:]

    def touch(self):
        self._index = None

    def dense(self, q: np.ndarray, k: int, docs: set[int], sig: str) -> list[tuple[int, float]]:
        ids, doc_ids, mat = self._vectors(sig)
        if not len(ids) or not docs or mat.shape[1] != q.shape[0]:
            return []
        s = mat @ q
        s[~np.isin(doc_ids, list(docs))] = -9
        k = min(k, len(s))
        top = np.argpartition(-s, k - 1)[:k]
        top = top[np.argsort(-s[top])]
        return [(int(ids[i]), float(s[i])) for i in top if s[i] > -9]

    def keyword(self, text: str, k: int, docs: set[int]) -> list[tuple[int, float]]:
        terms = list(dict.fromkeys(search_terms(text, query=True)))[:64]
        if not terms or not docs:
            return []
        match = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
        marks = ",".join(str(int(d)) for d in docs)
        rows = self.all(
            f"SELECT words.rowid AS id, bm25(words) AS s FROM words JOIN chunks c ON c.id=words.rowid "
            f"WHERE words MATCH ? AND c.doc_id IN ({marks}) ORDER BY s LIMIT ?", (match, k))
        return [(r["id"], -r["s"]) for r in rows]

    def chunks(self, ids: list[int]) -> dict[int, dict]:
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        rows = self.all(f"SELECT c.id,c.doc_id,c.seq,c.text,c.context,c.place,c.kind,c.page,c.ocr,c.lang,d.name AS doc "
                        f"FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id IN ({q})", ids)
        return {r["id"]: r for r in rows}

    def neighbors(self, doc_id: int, seq: int, n: int) -> list[dict]:
        return self.all("SELECT id,seq,text,place,kind,context FROM chunks WHERE doc_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                        (doc_id, seq - n, seq + n))

    def scope(self, collections: list[int] | None) -> set[int]:
        sql = "SELECT id FROM documents WHERE status='ready' AND enabled=1"
        if collections:
            sql += f" AND collection_id IN ({','.join(str(int(c)) for c in collections)})"
        return {r["id"] for r in self.all(sql)}

    # -- spreadsheet tables ----------------------------------------------
    def add_tables(self, doc_id: int, tables):
        for i, t in enumerate(tables):
            if not t.rows:
                continue
            name = f"t{doc_id}_{i + 1}"
            cols, used = [], set()
            for j, c in enumerate(t.columns):
                c = re.sub(r'["\[\]`;]', "", c).strip()[:60] or f"Column {j + 1}"
                base, n = c, 2
                while c.lower() in used:
                    c, n = f"{base} {n}", n + 1
                used.add(c.lower())
                vals = [r[j] for r in t.rows if j < len(r) and r[j] is not None]
                num = bool(vals) and sum(isinstance(v, (int, float)) for v in vals) >= 0.8 * len(vals)
                cols.append((c, "REAL" if num else "TEXT"))
            with self.lock:
                self.tdb.execute(f'DROP TABLE IF EXISTS "{name}"')
                self.tdb.execute(f'CREATE TABLE "{name}"(' + ",".join(f'"{c}" {"" if ty == "REAL" else "TEXT"}' for c, ty in cols) + ")")
                self.tdb.executemany(f'INSERT INTO "{name}" VALUES({",".join("?" * len(cols))})',
                                     [[(v if ty == "REAL" else None if v is None else str(v)) for v, (_, ty) in
                                       zip(list(r) + [None] * (len(cols) - len(r)), cols)] for r in t.rows])
                self.tdb.commit()
            self.run("INSERT INTO sheets(doc_id,tname,title,place,columns,nrows) VALUES(?,?,?,?,?,?)",
                     (doc_id, name, t.title, t.where, json.dumps(cols, ensure_ascii=False), len(t.rows)))

    def query_tables(self, sql: str, allowed: set[str], limit=60, seconds=6.0) -> tuple[list[str], list[tuple]]:
        """Run one read-only SELECT over the allowed tables. Anything else raises sqlite3.Error."""
        con = sqlite3.connect(f"{paths.TABLES_DB.as_uri()}?mode=ro", uri=True)
        try:
            ok = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, 33}  # 33 = recursive query
            low = {a.lower() for a in allowed}

            def guard(action, a, b, *_):
                if action not in ok or (action == sqlite3.SQLITE_READ and a and a.startswith("t") and re.fullmatch(r"t\d+_\d+", a) and a.lower() not in low) \
                        or (action == sqlite3.SQLITE_READ and (a or "").startswith("sqlite_")) \
                        or (action == sqlite3.SQLITE_FUNCTION and (b or "").lower() == "load_extension"):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            con.set_authorizer(guard)
            end = time.time() + seconds
            con.set_progress_handler(lambda: int(time.time() > end), 20000)
            cur = con.execute(sql)
            if not cur.description:
                raise sqlite3.OperationalError("The query returned no columns")
            return [d[0] for d in cur.description], cur.fetchmany(limit)
        finally:
            con.close()
