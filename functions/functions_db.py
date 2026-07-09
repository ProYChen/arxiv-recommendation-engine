import requests
import feedparser
import pandas as pd
from datetime import datetime, timedelta, timezone
import urllib, urllib.request
import sqlite3
import json


def initialize_db(db):
    """Create the SQLite database schema if it does not already exist.

    Sets up five tables used by the paper-recommendation pipeline:
    ``papers``, ``keywords``, ``ranking``, ``category_weights``, and
    ``feedback``. Safe to call multiple times since all tables are
    created with ``IF NOT EXISTS``.

    Args:
        db (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    
    cur.execute("""
    CREATE TABLE IF NOT EXISTS papers (
        arxiv_id TEXT PRIMARY KEY,
        title TEXT,
        abstract TEXT,
        authors TEXT,
        categories TEXT,
        published TEXT,
        updated TEXT,
        abs_url TEXT,
        ingested_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS keywords (
        keyword TEXT PRIMARY KEY,
        weight REAL,
        created_at TEXT,
        active INTEGER DEFAULT 1
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS ranking (
        run_id TEXT,
        arxiv_id TEXT,
        score REAL,
        explanation TEXT,
        run_timestamp TEXT,
        PRIMARY KEY (run_id, arxiv_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS category_weights (
        category TEXT PRIMARY KEY,
        weight REAL,
        created_at TEXT,
        active INTEGER DEFAULT 1
    )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS feedback (
        run_id TEXT,
        arxiv_id TEXT,
        label INTEGER,
        timestamp TEXT,
        PRIMARY KEY (run_id, arxiv_id)
    )
    """)

    
    
    conn.commit()
    conn.close()

def initialize_keywords(seed_keywords, db):
    """Seed the ``keywords`` table with an initial set of keywords.

    Existing keywords are left untouched (``INSERT OR IGNORE``), so this
    is safe to run on every startup without overwriting user-adjusted
    weights.

    Args:
        seed_keywords (list[tuple[str, float]]): List of
            ``(keyword, weight)`` pairs to insert.
        db (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    
    for kw, w in seed_keywords:
        cur.execute("""
        INSERT OR IGNORE INTO keywords (keyword, weight, created_at)
        VALUES (?, ?, ?)
        """, (kw, w, datetime.now(timezone.utc).isoformat()))
    
    conn.commit()
    conn.close()


def initialize_category(seed_categories, db):
    """Seed the ``category_weights`` table with an initial set of categories.

    Existing categories are left untouched (``INSERT OR IGNORE``), so
    this is safe to run on every startup without overwriting
    user-adjusted weights.

    Args:
        seed_categories (list[tuple[str, float]]): List of
            ``(category, weight)`` pairs to insert.
        db (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    
    for cat, weight in seed_categories:
        cur.execute("""
        INSERT OR IGNORE INTO category_weights
        (category, weight, created_at)
        VALUES (?, ?, ?)
        """, (
            cat,
            weight,
            datetime.now(timezone.utc).isoformat()
        ))
    
    conn.commit()
    conn.close()

def load_keywords(db_path):
    """Load all active keywords and their weights from the database.

    Args:
        db_path (str): Path to the SQLite database file.

    Returns:
        dict[str, float]: Mapping of keyword to its current weight, for
            all keywords where ``active=1``.
    """
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute("SELECT keyword, weight FROM keywords WHERE active=1")
    rows = cur.fetchall()

    conn.close()

    return dict(rows)

def normalize_paper(p):
    """Normalize a raw paper record into the format stored in the database.

    Collapses whitespace in the title and abstract, serializes the
    ``authors`` and ``categories`` fields to JSON strings, and stamps
    the record with the current ingestion time.

    Args:
        p (dict): Raw paper data. Expected keys: ``arxiv_id``, ``title``,
            ``abstract``, ``authors``, ``categories``, ``published``,
            ``updated``, ``abs_url``.

    Returns:
        dict: Normalized paper record ready for insertion via
            :func:`insert_paper`.
    """
    return {
        "arxiv_id": p["arxiv_id"],
        "title": " ".join(p["title"].split()),
        "abstract": " ".join(p["abstract"].split()),
        "authors": json.dumps(p["authors"]),
        "categories": json.dumps(p["categories"]),
        "published": p["published"],
        "updated": p["updated"],
        "abs_url": p["abs_url"],
        "ingested_at": datetime.now(timezone.utc).isoformat()
    }

def insert_paper(conn, paper):
    """Insert a single normalized paper record into the ``papers`` table.

    Uses ``INSERT OR IGNORE``, so papers that already exist (matched by
    ``arxiv_id``) are silently skipped rather than causing an error.

    Args:
        conn (sqlite3.Connection): Open connection to the database.
        paper (dict): Normalized paper record, typically produced by
            :func:`normalize_paper`.

    Returns:
        None
    """
    cur = conn.cursor()

    cur.execute("""
        INSERT OR IGNORE INTO papers (
            arxiv_id, title, abstract, authors,
            categories, published, updated, abs_url, ingested_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            paper["arxiv_id"],
            paper["title"],
            paper["abstract"],
            paper["authors"],
            paper["categories"],
            paper["published"],
            paper["updated"],
            paper["abs_url"],
            paper["ingested_at"]
        ))

    conn.commit()

def ingest(papers, conn):
    """Normalize and insert a batch of raw paper records.

    Args:
        papers (list[dict]): Raw paper records to ingest, each in the
            format expected by :func:`normalize_paper`.
        conn (sqlite3.Connection): Open connection to the database.

    Returns:
        None
    """
    seen = 0

    for p in papers:
        paper = normalize_paper(p)
        insert_paper(conn, paper)
        seen += 1

    print(f"Ingested {seen} papers")


def insert_keyword(keyword, weight, db):
    """Insert a new keyword with an initial weight, if it doesn't already exist.

    Args:
        keyword (str): The keyword to add.
        weight (float): Initial weight to assign to the keyword.
        db (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()

    cur.execute("""
    INSERT OR IGNORE INTO keywords
    (keyword, weight, created_at)
    VALUES (?, ?, ?)
    """, (
        keyword,
        weight,
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()


def insert_feedback(run_id, arxiv_id, label, db):
    """Record user feedback (relevant/irrelevant) for a ranked paper.

    Overwrites any existing feedback for the same ``(run_id, arxiv_id)``
    pair via ``INSERT OR REPLACE``.

    Args:
        run_id (str): Identifier of the ranking run the feedback belongs to.
        arxiv_id (str): arXiv identifier of the paper being labeled.
        label (int): Feedback label, typically ``1`` for relevant and
            ``0`` (or ``-1``) for irrelevant.
        db (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()

    cur.execute("""
    INSERT OR REPLACE INTO feedback
    (run_id, arxiv_id, label, timestamp)
    VALUES (?, ?, ?, ?)
    """, (
        run_id,
        arxiv_id,
        label,
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()



def get_keyword_weight(keyword, conn):
    """Fetch the current weight of a single keyword.

    Args:
        keyword (str): The keyword to look up.
        conn (sqlite3.Connection): Open connection to the database.

    Returns:
        float | None: The keyword's current weight, or ``None`` if the
            keyword does not exist.
    """
    cur = conn.cursor()

    cur.execute("""
    SELECT weight
    FROM keywords
    WHERE keyword = ?
    """, (keyword,))

    row = cur.fetchone()

    if row is None:
        return None

    return row[0]
    
def update_keyword_weight(
    keyword,
    delta,
    conn,
    min_weight=0.0,
    max_weight=10.0
):
    """Adjust a keyword's weight by a delta, clipped to a valid range.

    Does nothing if the keyword does not exist. Does not commit the
    transaction; the caller is responsible for calling ``conn.commit()``.

    Args:
        keyword (str): The keyword to update.
        delta (float): Amount to add to the current weight (can be negative).
        conn (sqlite3.Connection): Open connection to the database.
        min_weight (float): Minimum allowed weight after clipping.
            Defaults to 0.0.
        max_weight (float): Maximum allowed weight after clipping.
            Defaults to 10.0.

    Returns:
        None
    """
    cur = conn.cursor()

    cur.execute("""
    SELECT weight
    FROM keywords
    WHERE keyword = ?
    """, (keyword,))

    row = cur.fetchone()

    if row is None:
        return

    old_weight = row[0]

    new_weight = old_weight + delta

    # clip
    new_weight = max(
        min_weight,
        min(max_weight, new_weight)
    )

    cur.execute("""
    UPDATE keywords
    SET weight = ?
    WHERE keyword = ?
    """, (
        new_weight,
        keyword
    ))


def update_category_weight(
    category,
    delta,
    conn,
    min_weight=0.0,
    max_weight=10.0
):
    """Adjust a category's weight by a delta, clipped to a valid range.

    Does nothing if the category does not exist. Does not commit the
    transaction; the caller is responsible for calling ``conn.commit()``.

    Args:
        category (str): The category to update.
        delta (float): Amount to add to the current weight (can be negative).
        conn (sqlite3.Connection): Open connection to the database.
        min_weight (float): Minimum allowed weight after clipping.
            Defaults to 0.0.
        max_weight (float): Maximum allowed weight after clipping.
            Defaults to 10.0.

    Returns:
        None
    """
    cur = conn.cursor()

    cur.execute("""
    SELECT weight
    FROM category_weights
    WHERE category = ?
    """, (category,))

    row = cur.fetchone()

    if row is None:
        return

    old_weight = row[0]

    new_weight = old_weight + delta

    new_weight = max(
        min_weight,
        min(max_weight, new_weight)
    )

    cur.execute("""
    UPDATE category_weights
    SET weight = ?
    WHERE category = ?
    """, (
        new_weight,
        category
    ))

def update_weights_from_feedback(
    run_id,
    db,
    learning_rate=0.2
):
    """Update keyword and category weights based on collected feedback.

    Joins the ``feedback`` table with the ``ranking`` table for a given
    run, then nudges the weight of every matched keyword and category
    up (for relevant labels) or down (for irrelevant labels) by
    ``learning_rate``.

    Args:
        run_id (str): Identifier of the ranking run whose feedback
            should be applied.
        db (str): Path to the SQLite database file.
        learning_rate (float): Magnitude of the weight adjustment applied
            per feedback label. Defaults to 0.2.

    Returns:
        None
    """
    conn = sqlite3.connect(db)
    cur = conn.cursor()

    # join feedback with ranking explanations
    cur.execute("""
    SELECT
        f.arxiv_id,
        f.label,
        r.explanation
    FROM feedback f
    JOIN ranking r
    ON f.run_id = r.run_id
    AND f.arxiv_id = r.arxiv_id
    WHERE f.run_id = ?
    """, (run_id,))

    rows = cur.fetchall()

    for arxiv_id, label, explanation_json in rows:

        explanation = json.loads(explanation_json)

        matched_keywords = set(
            explanation.get("matched_keywords", [])
        )

        categories = set(
            explanation.get("categories", [])
        )

        # relevant -> +lr
        # irrelevant -> -lr
        delta = learning_rate if label == 1 else -learning_rate

        # update keywords
        for kw in matched_keywords:

            update_keyword_weight(
                kw,
                delta,
                conn
            )

        # update categories
        for cat in categories:

            update_category_weight(
                cat,
                delta,
                conn
            )

    conn.commit()
    conn.close()

    print(f"Updated weights for run: {run_id}")


def show_keywords(db):
    """Retrieve all keywords as a DataFrame, sorted by weight descending.

    Args:
        db (str): Path to the SQLite database file.

    Returns:
        pandas.DataFrame: Columns ``keyword``, ``weight``, ``active``,
            ``created_at``.
    """
    conn = sqlite3.connect(db)

    query = """
    SELECT
        keyword,
        weight,
        active,
        created_at
    FROM keywords
    ORDER BY weight DESC
    """

    df = pd.read_sql_query(
        query,
        conn
    )

    conn.close()

    return df


def show_category_weights(db):
    """Retrieve all category weights as a DataFrame, sorted by weight descending.

    Args:
        db (str): Path to the SQLite database file.

    Returns:
        pandas.DataFrame: Columns ``category``, ``weight`` (rounded to 3
            decimal places), ``active``.
    """
    conn = sqlite3.connect(db)

    query = """
    SELECT
        category,
        ROUND(weight, 3) AS weight,
        active
    FROM category_weights
    ORDER BY weight DESC
    """

    df = pd.read_sql_query(
        query,
        conn
    )

    conn.close()

    return df