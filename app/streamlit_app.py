"""ArXiv Digest Review Page.

Streamlit app for reviewing a single ranking run's papers, submitting
relevant/irrelevant feedback per paper, adding new tracked keywords,
and triggering the feedback-based weight update.

Reads the ranking run to display from the ``run_id`` query parameter
(falling back to the most recent run in the database if not provided),
then renders each paper with its score, authors, and abstract, plus
thumbs-up/thumbs-down buttons that record feedback via
``functions.functions_db.insert_feedback``.

Also exposes two admin actions:
    - Add a new keyword to the ranking model (``insert_keyword``).
    - Re-learn keyword/category weights from collected feedback for
      the current run (``update_weights_from_feedback``).

Expects a SQLite database at ``<project_root>/data/arxiv.db`` with
``ranking``, ``papers``, ``keywords``, and ``category_weights`` tables
(see ``functions.functions_db.initialize_db``).

Run with:
    streamlit run app/streamlit_app.py
"""

import streamlit as st
import sqlite3
import pandas as pd
import json
from pathlib import Path
import sys

# project_root is one level up from moduleA
sys.path.append(str(Path(__file__).resolve().parent.parent))
from functions.functions_db import (
    insert_feedback,
    insert_keyword,
    update_weights_from_feedback
)

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "arxiv.db"
#DB_PATH = "./data/arxiv.db"

# NOTE: set_page_config must be the first Streamlit command executed,
# before any other st.* call (including st.title).
st.set_page_config(layout="wide")
st.title("ArXiv Updates")

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()
cur.execute("""
    SELECT run_id
    FROM ranking
    ORDER BY run_timestamp DESC
    LIMIT 1
    """)
row = cur.fetchone()
latest_run_id = row[0] if row else None

RUN_ID = st.query_params.get("run_id", latest_run_id)

query = """
SELECT
    r.run_id,
    r.arxiv_id,
    r.score,
    p.title,
    p.authors,
    p.abstract
FROM ranking r
JOIN papers p
ON r.arxiv_id = p.arxiv_id
WHERE r.run_id = ?
ORDER BY r.score DESC
"""
df = pd.read_sql_query(
    query,
    conn,
    params=(RUN_ID,)
)
conn.close()

for idx, (_, row) in enumerate(df.iterrows(), start=1):
    arxiv_url = f"https://arxiv.org/abs/{row['arxiv_id']}"
    # order number + score + hyperlinked title
    st.markdown(
            f"""
        <div style="font-size:28px; font-weight:700;">
        {idx}. [{row['score']:.2f}]
        <a href="{arxiv_url}" target="_blank">
        {row['title']}
        </a>
        </div>
        """,
            unsafe_allow_html=True
        )
    authors = json.loads(row["authors"])
    st.write(", ".join(authors))
    with st.expander("Abstract"):
        st.write(row["abstract"])
    col1, col2 = st.columns(2)
    if col1.button(
        "👍 Relevant",
        key=f"up_{row['arxiv_id']}"
    ):
        insert_feedback(
            RUN_ID,
            row["arxiv_id"],
            1,
            db=DB_PATH
        )
        st.success("Marked relevant")
    if col2.button(
        "👎 Irrelevant",
        key=f"down_{row['arxiv_id']}"
    ):
        insert_feedback(
            RUN_ID,
            row["arxiv_id"],
            0,
            db=DB_PATH
        )
        st.warning("Marked irrelevant")
    st.divider()

st.header("Add New Keyword")
new_keyword = st.text_input("Keyword")
new_weight = st.number_input(
    "Initial Weight",
    min_value=0.0,
    max_value=10.0,
    value=3.0,
    step=0.1
)
if st.button("Add Keyword"):
    insert_keyword(
        new_keyword,
        new_weight,
        db=DB_PATH
    )
    st.success(f"Added keyword: {new_keyword}")

st.divider()
st.header("Update Ranking Model")
if st.button("Learn from feedback"):
    update_weights_from_feedback(
        RUN_ID,
        db=DB_PATH,
        learning_rate=0.2
    )
    st.success("Ranking weights updated")