import pandas as pd
from datetime import datetime, timedelta, timezone
import urllib, urllib.request
import sqlite3
import json
import re
from functions.functions_db import load_keywords

def compute_keyword_score(text, keyword_dict):
    """Score a text against a dictionary of weighted keywords.

    Performs whole-word/phrase matching (not substring matching) so
    that, for example, "AI" does not match inside "pAInt".

    Args:
        text (str): The text to search (e.g. a paper's title + abstract).
        keyword_dict (dict[str, float]): Mapping of keyword to its weight.

    Returns:
        tuple[float, list[str]]: A ``(score, matched)`` pair, where
            ``score`` is the sum of weights for all matched keywords and
            ``matched`` is the list of keywords that were found in the text.
    """
    text_lower = text.lower()

    score = 0.0
    matched = []

    for kw, weight in keyword_dict.items():
        kw_lower = kw.lower()

        # phrase-safe match
        pattern = r"\b" + re.escape(kw_lower) + r"\b"

        if re.search(pattern, text_lower):
            score += weight
            matched.append(kw)

    return score, matched

def load_category_weights(db_path):
    """Load all active category weights from the database.

    Args:
        db_path (str): Path to the SQLite database file.

    Returns:
        dict[str, float]: Mapping of category code to its current weight,
            for all categories where ``active = 1``.
    """
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT category, weight
        FROM category_weights
        WHERE active = 1
        """)

    rows = cur.fetchall()

    conn.close()

    return dict(rows)

def compute_category_score(categories, category_weights):
    """Sum the weights of a paper's categories.

    Categories with no entry in ``category_weights`` contribute 0.

    Args:
        categories (list[str]): Category codes assigned to the paper.
        category_weights (dict[str, float]): Mapping of category code
            to weight.

    Returns:
        float: Total category score.
    """
    return sum(
        category_weights.get(c, 0.0)
        for c in categories
    )

def rank_paper(paper, keyword_dict, category_weights):
    """Compute a relevance score and explanation for a single paper.

    Combines a keyword-match score (from the title and abstract) with
    a category score into a single total score, along with an
    explanation dict describing how the score was derived.

    Args:
        paper (dict): Paper record with at least ``title``, ``abstract``,
            and ``categories`` keys.
        keyword_dict (dict[str, float]): Mapping of keyword to weight.
        category_weights (dict[str, float]): Mapping of category code
            to weight.

    Returns:
        tuple[float, dict]: A ``(total_score, explanation)`` pair.
            ``explanation`` contains ``keyword_score``, ``category_score``,
            ``matched_keywords``, and ``categories``, and is intended to
            be JSON-serialized and stored alongside the score (e.g. for
            later use by :func:`functions_db.update_weights_from_feedback`).
    """
    text = (paper["title"] + " " + paper["abstract"]).lower()

    kw_score, matched_keywords = compute_keyword_score(
        text,
        keyword_dict
    )

    cat_score = compute_category_score(
        paper["categories"],
        category_weights
    )

    total_score = kw_score + cat_score

    explanation = {
        "keyword_score": kw_score,
        "category_score": cat_score,
        "matched_keywords": matched_keywords,
        "categories": paper["categories"]
    }

    return total_score, explanation

def rank_papers(papers, db_path):
    """Score and sort a list of papers by relevance, highest first.

    Loads the current keyword and category weights from the database,
    scores every paper with :func:`rank_paper`, and returns the list
    sorted by descending score.

    Args:
        papers (list[dict]): Paper records to rank, each with at least
            ``title``, ``abstract``, and ``categories`` keys.
        db_path (str): Path to the SQLite database file.

    Returns:
        list[dict]: Copies of the input papers, each augmented with
            ``score`` (float) and ``explanation`` (dict) keys, sorted by
            ``score`` descending.
    """
    keyword_dict = load_keywords(db_path)
    category_weights = load_category_weights(db_path)

    ranked = []

    for p in papers:

        score, explanation = rank_paper(
            p,
            keyword_dict,
            category_weights
        )

        ranked.append({
            **p,
            "score": score,
            "explanation": explanation
        })

    ranked.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    return ranked

def store_ranking(run_id, ranked_papers, db_path):
    """Persist ranked paper scores and explanations to the ``ranking`` table.

    Existing rows for the same ``(run_id, arxiv_id)`` pair are
    overwritten via ``INSERT OR REPLACE``.

    Args:
        run_id (str): Identifier for this ranking run.
        ranked_papers (list[dict]): Papers with ``arxiv_id``, ``score``,
            and ``explanation`` keys, as produced by :func:`rank_papers`.
        db_path (str): Path to the SQLite database file.

    Returns:
        None
    """
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    run_time = datetime.now(timezone.utc).isoformat()

    for p in ranked_papers:

        cur.execute("""
        INSERT OR REPLACE INTO ranking (
            run_id,
            arxiv_id,
            score,
            explanation,
            run_timestamp
        )
        VALUES (?, ?, ?, ?, ?)
        """, (
            run_id,
            p["arxiv_id"],
            p["score"],
            json.dumps(p["explanation"]),
            run_time
        ))

    conn.commit()
    conn.close()

def show_ranked_summary(ranked_papers, top_k=20):
    """Print a quick console summary of the top-ranked papers.

    Args:
        ranked_papers (list[dict]): Papers with ``score``, ``title``,
            and ``authors`` keys, sorted by relevance (highest first).
        top_k (int): Maximum number of papers to print. Defaults to 20.

    Returns:
        None
    """
    for i, p in enumerate(ranked_papers[:top_k], 1):
        print(f"{i}. {p['score']:.2f}")
        print(p["title"])
        print(", ".join(p["authors"]))
        print("-" * 60)


def run_ranking(run_id, papers, db_path):
    """Rank a batch of papers and store the results in one step.

    Convenience wrapper that calls :func:`rank_papers` followed by
    :func:`store_ranking`.

    Args:
        run_id (str): Identifier for this ranking run.
        papers (list[dict]): Paper records to rank.
        db_path (str): Path to the SQLite database file.

    Returns:
        list[dict]: The ranked papers, as returned by :func:`rank_papers`.
    """
    ranked = rank_papers(papers, db_path)

    store_ranking(
        run_id,
        ranked,
        db_path
    )

    return ranked


def create_email_body(ranked, review_link=None):
    """Build a plain-text digest email body from ranked papers.

    Args:
        ranked (list[dict]): Ranked papers with ``score``, ``title``,
            ``authors``, and ``arxiv_id`` keys.
        review_link (str | None): Optional URL to a feedback/review page.
            If provided, a call-to-action linking to it is appended.
            Defaults to None.

    Returns:
        str: The complete plain-text email body.
    """
    lines = []

    lines.append("Today's arXiv Digest")
    lines.append(datetime.now().strftime("%Y-%m-%d"))
    lines.append("")
    lines.append(f"{len(ranked)} papers matched your search.")
    lines.append("")

    for i, paper in enumerate(ranked, start=1):

        lines.append("-" * 60)
        lines.append(f"#{i}   Score: {paper['score']:.2f}")
        lines.append(paper["title"])
        lines.append(f"Authors: {', '.join(paper['authors'])}")
        lines.append(f"https://arxiv.org/abs/{paper['arxiv_id']}")
        lines.append("")

    if review_link is not None:
        lines.append("-" * 60)
        lines.append("Review and label these papers:")
        lines.append(review_link)
        lines.append("")
        lines.append("(Magic link valid for 2 hours)")

    return "\n".join(lines)


def create_html_email(ranked, review_link=None):
    """Build an HTML digest email body from ranked papers.

    Renders the same content as :func:`create_email_body` but as a
    styled HTML document suitable for sending via an email client that
    supports HTML rendering.

    Args:
        ranked (list[dict]): Ranked papers with ``score``, ``title``,
            ``authors``, and ``arxiv_id`` keys.
        review_link (str | None): Optional URL to a feedback/review page.
            If provided, a styled button linking to it is appended.
            Defaults to None.

    Returns:
        str: The complete HTML email body.
    """
    html = f"""
    <html>
    <body style="
        font-family:Arial,Helvetica,sans-serif;
        background-color:#f7f7f7;
        margin:0;
        padding:30px;
    ">
    
    <div style="
        max-width:750px;
        margin:0 auto;
        background:white;
        padding:40px 50px;
        border-radius:8px;
    ">
    
    <h2 style="margin-top:0;">
    Today's arXiv Digest
    </h2>
    
    <p>
    <b>{len(ranked)}</b> papers matched your interests.
    </p>
    
    <hr>
    """

    for i, paper in enumerate(ranked, start=1):

        authors = ", ".join(paper["authors"])

        html += f"""
        <div style="margin-bottom:28px;">

        <div style="font-size:15px; font-weight:bold; color:#1a73e8;">
        #{i} &nbsp;&nbsp;
        <span style="color:#1a73e8;">
        Score: {paper['score']:.2f}
        </span>
        </div>

        <div style="
            font-size:17px;
            font-weight:600;
            margin-top:6px;
            line-height:1.35;
        ">
            <a href="https://arxiv.org/abs/{paper['arxiv_id']}"
               style="text-decoration:none; color:#000000;">
                {paper['title']}
            </a>
        </div>

        <div style="margin-top:6px;">
            <b>Authors:</b> {authors}
        </div>

        <div style="margin-top:4px;">
            <a href="https://arxiv.org/abs/{paper['arxiv_id']}">
                https://arxiv.org/abs/{paper['arxiv_id']}
            </a>
        </div>

        </div>

        <hr>
        """

    if review_link is not None:

        html += f"""
        <div style="margin-top:30px; text-align:center;">

        <a href="{review_link}"
           style="
                background:#1a73e8;
                color:white;
                padding:14px 28px;
                text-decoration:none;
                border-radius:6px;
                font-size:18px;
                font-weight:bold;">
            Review & Label Papers
        </a>

        <p style="color:gray; font-size:14px;">
        Magic link valid for 2 hours.
        </p>

        </div>
        """

    html += """
    </body>
    </html>
    """

    return html