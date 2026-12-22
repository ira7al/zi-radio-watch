"""Keep the YouTube 24/7 radio live.

Judge by the public /live page, not by the kernel: a kernel can be "running"
while nothing reaches YouTube (that is how the 22 Dec outage lasted ~50 min).
Push a fresh Kaggle session only when the public page is genuinely not live.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

TOKEN = os.environ["KAGGLE_TOKEN"]
USER = os.environ.get("KAGGLE_USER", "iirahal")
SLUG = os.environ.get("KAGGLE_SLUG", "zi-radio-live")
API = "https://www.kaggle.com/api/v1"
LIVE_PAGE = os.environ.get("LIVE_PAGE", "https://www.youtube.com/@rahalofficialmusic/live")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/122.0.0.0 Safari/537.36")
# The channel's live stream key. The old key (v1ts-...) still authenticates but has
# no broadcast attached, so it produces dead air; never let it back into the source.
KEY_OLD = "v1ts-aq0w-7ryu-e8q0-c33j"
KEY_NEW = "eszu-54mv-2y00-t38s-2s80"
# A fresh session needs ~4 minutes to build the reel before it can publish.
GRACE_SECONDS = 10 * 60


def call(url, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        raw = r.read().decode() or "{}"
        return json.loads(raw)


def is_live():
    """True if the public /live page is live, False if not, None if we cannot tell."""
    try:
        req = urllib.request.Request(
            LIVE_PAGE, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
        with urllib.request.urlopen(req, timeout=60) as r:
            final = r.geturl()
            html = r.read().decode("utf-8", "replace")
        # When the channel is live, /live serves the watch page in place (no
        # redirect) and carries isLive plus a "N watching now" count. When it is
        # not live the same URL serves the plain channel page and neither appears.
        if '"isLive":true' in html and "watching now" in html:
            return True
        print("live markers absent (final url %s)" % final)
        return False
    except Exception as e:  # noqa: BLE001
        print("live check failed:", repr(e))
        return None


def session_age_seconds():
    """Seconds since the current session started, or None if unknown."""
    try:
        data = call("%s/kernels/list?user=%s&search=%s" % (API, USER, SLUG))
        for k in data:
            if k.get("ref", "").endswith("/" + SLUG):
                ts = k.get("lastRunTime")
                if not ts:
                    return None
                # e.g. 2026-12-22T03:57:01.123Z
                ts = ts.replace("Z", "+00:00")
                from datetime import datetime, timezone
                started = datetime.fromisoformat(ts)
                return (datetime.now(timezone.utc) - started).total_seconds()
    except Exception as e:  # noqa: BLE001
        print("session age unavailable:", repr(e))
    return None


def push():
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.exists(os.path.join(here, "zi_radio.py")):
        src = open(os.path.join(here, "zi_radio.py")).read()
    else:
        src = base64.b64decode(os.environ["RADIO_SRC_B64"]).decode()
    src = src.replace(KEY_OLD, KEY_NEW)
    body = {
        "slug": "%s/%s" % (USER, SLUG),
        "newTitle": SLUG.replace("-", " "),
        "text": src,
        "language": "python",
        "kernelType": "script",
        "isPrivate": True,
        "enableGpu": False,
        "enableTpu": False,
        "enableInternet": True,
        "datasetDataSources": [os.environ.get("KAGGLE_DATASET", "iirahal/rahal-flow-clips")],
        "competitionDataSources": [],
        "kernelDataSources": [],
        "modelDataSources": [],
        "categoryIds": [],
        "sessionTimeoutSeconds": 43200,
    }
    res = call("%s/kernels/push" % API, "POST", body)
    print("pushed version", res.get("versionNumber"), res.get("url"), res.get("error") or "")
    return 0 if not res.get("error") else 1


def main():
    if os.environ.get("FORCE", "0") in ("1", "true", "yes"):
        # Hand-off from the kernel: it asks a few minutes before its own exit.
        # Never start a second session while the old one still feeds YouTube -
        # two ingestions on one key make YouTube refuse the stream.
        print("hand-off requested: waiting for the running session to finish")
        for _ in range(60):
            try:
                status = call("%s/kernels/status?userName=%s&kernelSlug=%s" % (API, USER, SLUG)).get("status")
            except Exception as e:  # noqa: BLE001
                print("status check failed:", repr(e))
                status = None
            if status not in ("running", "queued"):
                print("kernel is", status, "- pushing the replacement now")
                return push()
            time.sleep(15)
        print("kernel still busy after 15 minutes - leaving it alone")
        return 0
    live = is_live()
    print("public /live:", {True: "live", False: "NOT live", None: "unknown"}[live])

    status = None
    try:
        st = call("%s/kernels/status?userName=%s&kernelSlug=%s" % (API, USER, SLUG))
        status = st.get("status")
        print("kernel status:", status, st.get("failureMessage") or "")
    except Exception as e:  # noqa: BLE001
        print("kernel status failed:", repr(e))

    if live is True:
        print("already live - nothing to do")
        return 0

    if live is None:
        # We cannot see the public page. Only act when the kernel itself is down.
        if status in ("running", "queued"):
            print("live check unknown and kernel busy - leaving it alone")
            return 0
        print("live check unknown and kernel not running - pushing")
        return push()

    # Public page says not live.
    if status in ("running", "queued"):
        age = session_age_seconds()
        if age is not None and age < GRACE_SECONDS:
            print("session started %ds ago - still building, not pushing yet" % int(age))
            return 0
        print("kernel busy but the stream is down (age %s) - pushing" % (age,))
    return push()


if __name__ == "__main__":
    sys.exit(main())
