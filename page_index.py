"""Local, content-addressed page text. One process writes each complete PDF."""
from contextlib import contextmanager
from hashlib import file_digest, sha256
import sqlite3

import pypdf


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def key(sha):
    return f"ws1:{pypdf.__version__}:{sha}"


def extract(path, expected):
    """Workers only read the original. Never give them SQLite connections."""
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Source changed")
        stream.seek(0)
        reader = pypdf.PdfReader(stream)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF")
        pages = [" ".join((page.extract_text() or "").split()) for page in reader.pages]
        if not pages:
            raise ValueError("No PDF pages")
        return pages


@contextmanager
def connect(study, *, readonly=False):
    root = study.resolve().parent
    folder = root / "_library"
    file = folder / "pages.sqlite3"
    if folder.resolve() != folder or file.resolve() != file:
        raise ValueError("Unexpected library path")
    if not readonly:
        folder.mkdir(exist_ok=True)
    db = sqlite3.connect(file.as_uri() + ("?mode=ro" if readonly else "?mode=rwc"),
                         uri=True, timeout=15)
    try:
        db.execute("PRAGMA cache_size=-2048")
        if not readonly:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS docs(
                    doc TEXT PRIMARY KEY, total INTEGER NOT NULL, checksum TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS pages(
                    doc TEXT NOT NULL, page INTEGER NOT NULL, body TEXT NOT NULL,
                    checksum TEXT NOT NULL, UNIQUE(doc,page));
            """)
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS tokens USING fts5("
                           "body,content='pages',content_rowid='rowid')")
            except sqlite3.OperationalError as exc:
                if "no such module: fts5" not in str(exc).lower():
                    raise
            else:
                # Backfill once if a runtime without FTS5 created the database.
                if not db.execute("PRAGMA user_version").fetchone()[0]:
                    with db:
                        db.execute("INSERT INTO tokens(tokens) VALUES ('rebuild')")
                        db.execute("PRAGMA user_version=1")
        yield db
    finally:
        db.close()


def has_fts(db):
    if not db.execute("PRAGMA user_version").fetchone()[0]:
        return False
    try:
        db.execute("SELECT rowid FROM tokens LIMIT 0")
    except sqlite3.OperationalError as exc:
        if "no such module: fts5" not in str(exc).lower():
            raise
        return False
    return True


def fingerprint(doc, page, text):
    return sha256(f"{doc}:{page}:{text}".encode()).hexdigest()


def read(db, sha):
    doc = key(sha)
    meta = db.execute("SELECT total,checksum FROM docs WHERE doc=?", (doc,)).fetchone()
    if meta is None:
        return None
    pages = []
    checksum = sha256()
    for number, body in db.execute(
            "SELECT page,body FROM pages WHERE doc=? ORDER BY page", (doc,)):
        if number != len(pages) + 1:
            raise ValueError("Out-of-order indexed pages")
        pages.append(body)
        checksum.update(fingerprint(doc, number, body).encode())
    if (len(pages), checksum.hexdigest()) != meta:
        raise ValueError("Damaged page index")
    return pages


def save(db, sha, pages):
    if not pages:
        raise ValueError("No PDF pages")
    doc = key(sha)
    checksum = sha256()
    indexed = has_fts(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if read(db, sha) is not None:
            return
        for number, body in enumerate(pages, 1):
            stamp = fingerprint(doc, number, body)
            checksum.update(stamp.encode())
            row = db.execute("INSERT INTO pages(doc,page,body,checksum) VALUES (?,?,?,?)",
                             (doc, number, body, stamp))
            if indexed:
                db.execute("INSERT INTO tokens(rowid,body) VALUES (?,?)", (row.lastrowid, body))
        db.execute("INSERT INTO docs VALUES (?,?,?)", (doc, len(pages), checksum.hexdigest()))


def find(db, documents, phrase, *, exact=False, limit=20):
    """Rank token hits first, then recover literal substrings even at citation boundaries."""
    phrase = " ".join(phrase.split())
    if not phrase or "\0" in phrase or not 1 <= limit <= 1000:
        raise ValueError("Expected a nonempty search phrase and limit 1-1000")
    indexed = has_fts(db)
    db.execute("CREATE TEMP TABLE IF NOT EXISTS scope(doc TEXT PRIMARY KEY, label TEXT)")
    db.execute("DELETE FROM scope")
    db.executemany("INSERT INTO scope VALUES (?,?)",
                   ((key(sha), name) for sha, name in documents.items()))
    count = db.execute("SELECT count(*) FROM docs JOIN scope USING(doc)").fetchone()[0]
    if count != len(documents):
        raise ValueError("Rebuild missing index entries")
    hits, seen = [], set()
    def collect(cursor):
        for doc, group, page, body, checksum in cursor:
            if checksum != fingerprint(doc, page, body):
                raise ValueError("Damaged indexed page")
            if (doc, page) not in seen:
                seen.add((doc, page))
                if len(hits) < limit:
                    hits.append(dict(group=group, page=page))

    if indexed:
        query = '"' + phrase.replace('"', '""') + '"'
        if not exact:
            collect(db.execute("""
                SELECT p.doc,s.label,p.page,p.body,p.checksum FROM tokens
                JOIN pages p ON p.rowid=tokens.rowid JOIN scope s ON s.doc=p.doc
                WHERE tokens MATCH ? ORDER BY rank,s.label,p.page""", (query,)))
        else:
            collect(db.execute("""
                SELECT p.doc,s.label,p.page,p.body,p.checksum FROM tokens
                JOIN pages p ON p.rowid=tokens.rowid JOIN scope s ON s.doc=p.doc
                WHERE tokens MATCH ? AND instr(p.body,?) ORDER BY rank,s.label,p.page""",
                               (query, phrase)))
    direct = len(seen)
    db.create_function("fold", 1, str.casefold)
    condition = "instr(p.body,?)" if exact else "instr(fold(p.body),?)"
    collect(db.execute(f"""
        SELECT p.doc,s.label,p.page,p.body,p.checksum FROM scope s
        CROSS JOIN pages p ON p.doc=s.doc WHERE {condition} ORDER BY s.label,p.page""",
                       (phrase if exact else phrase.casefold(),)))
    return dict(documents=count, matches=len(seen), hits=hits, fts5=indexed,
                literal_extra=len(seen)-direct, truncated=len(seen)>limit)
