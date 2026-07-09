import requests
import feedparser
import pandas as pd
from datetime import datetime, timedelta, timezone
import json
import urllib, urllib.request
import sqlite3
from zoneinfo import ZoneInfo


# --- build category query ---
def fetch_papers_yesterday(CATEGORIES, max_results=20):
    """Fetch arXiv papers published "yesterday" (US Eastern time).

    Queries the arXiv API for the given categories, sorted by most
    recent submission date, then filters the results down to only
    those entries whose published date falls on yesterday's date in
    the America/New_York timezone.

    Args:
        CATEGORIES (list[str]): arXiv category codes to search
            (e.g. ``["cs.AI", "cs.LG"]``). Combined with OR logic.
        max_results (int): Maximum number of results to request from
            the arXiv API before filtering by date. Defaults to 20.

    Returns:
        list[dict]: One dict per matching paper, each with keys
            ``arxiv_id``, ``title``, ``abstract``, ``authors``
            (list[str]), ``categories`` (list[str]), ``published``,
            ``updated``, and ``abs_url``.

    Note:
        Since ``max_results`` limits the raw arXiv query (not the
        filtered output), a small value combined with a low-volume
        category may return fewer papers than actually exist for
        yesterday. Increase ``max_results`` if you suspect papers are
        being missed.
    """
    search_query = " OR ".join([f"cat:{c}" for c in CATEGORIES])
    
    url = (
        "http://export.arxiv.org/api/query?"
        f"search_query={search_query}"
        "&sortBy=submittedDate"
        "&sortOrder=descending"
        "&start=0"
        f"&max_results={max_results}"
    )
    
    # --- define yesterday (UTC) ---
    et = ZoneInfo("America/New_York")
    # current time in US Eastern
    now_et = datetime.now(et)
    
    # define yesterday range in ET
    today_et = now_et.date()
    yesterday_et = today_et - timedelta(days=1)
    
    papers_yesterday = []
    # --- fetch feed ---
    response = requests.get(url, timeout=30)
    print(response)
    feed = feedparser.parse(response.text)
    
    # --- parse entries ---
    for entry in feed.entries:
    
        published_dt = datetime.strptime(
            entry.published,
            "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=ZoneInfo("UTC")).astimezone(et)
    
        if published_dt.date() != yesterday_et:
            continue
    
        papers_yesterday.append({
            "arxiv_id": entry.id.split("/abs/")[-1],
            "title": entry.title.strip().replace("\n", " "),
            "abstract": entry.summary.strip().replace("\n", " "),
            "authors": [a.name for a in entry.authors],
            "categories": [t.term for t in entry.tags],
            "published": entry.published,
            "updated": entry.updated,
            "abs_url": entry.id,
        })
    
    print(f"Fetched {len(papers_yesterday)} papers from yesterday.")
    return papers_yesterday