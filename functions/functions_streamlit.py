import socket
import subprocess
import sys
import os
from pathlib import Path
from itsdangerous import URLSafeTimedSerializer

PORT = 8501
Morepath = "./"
APP = Morepath + "app/streamlit_app.py"
KEY_FILE = Path("secret.key")
SECRET_KEY = KEY_FILE.read_text().strip()
serializer = URLSafeTimedSerializer(SECRET_KEY)


def generate_magic_link(base_url, run_id):
    """Generate a signed, time-limited "magic link" URL for a ranking run.

    Encodes the ``run_id`` into a signed token using the app's secret
    key, so the resulting URL can be safely shared (e.g. in a digest
    email) and later verified/expired without a separate session store.

    Args:
        base_url (str): The base URL of the review page (e.g.
            ``"https://myapp.com/review"``).
        run_id (str): Identifier of the ranking run to embed in the token.

    Returns:
        str: A complete URL of the form
            ``"{base_url}?token={token}&run_id={run_id}"``.
    """
    token = serializer.dumps(
        {
            "run_id": run_id,
        }
    )
    return (
        f"{base_url}"
        f"?token={token}"
        f"&run_id={run_id}"
    )


def streamlit_is_running():
    """Check whether a Streamlit server is already listening on ``PORT``.

    Returns:
        bool: True if a process is accepting connections on
            ``127.0.0.1:PORT``, False otherwise.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def ensure_streamlit_running():
    """Start the Streamlit app if it isn't already running.

    Checks :func:`streamlit_is_running` first; if the app is already up,
    this is a no-op. Otherwise, launches it as a detached background
    process (via ``start_new_session=True``) and writes its PID to
    ``run/streamlit.pid`` so it can be tracked or killed later.

    Returns:
        None
    """
    if streamlit_is_running():
        return
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            APP,
            "--server.port",
            str(PORT),
            "--server.headless",
            "true",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    with open(Morepath + "run/streamlit.pid", "w") as f:
        f.write(str(proc.pid))