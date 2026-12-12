"""
Canvas -> Google Tasks weekly sync (uses your Canvas calendar feed, no token needed).

One-time setup (run on your own computer):
    pip install requests google-api-python-client google-auth-oauthlib tzdata icalendar
    python canvas_to_tasks.py --auth      # prints the Google secrets you need

Weekly run (GitHub Actions does this for you):
    python canvas_to_tasks.py

Environment variables:
    CANVAS_ICS_URL       your Canvas Calendar Feed link
    GOOGLE_CLIENT_ID
    GOOGLE_CLIENT_SECRET
    GOOGLE_REFRESH_TOKEN
    TIMEZONE             optional, default America/New_York
"""
import os
import re
import sys
import datetime as dt
from zoneinfo import ZoneInfo

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/tasks"]
LIST_NAME = "Assignments"

# Rename classes here. Left = the tag exactly as Canvas shows it, right = what you want.
COURSE_NAMES = {
    "MWF1010_COMM_2014_83419_202609": "Comm", "MATH_3134_87672_202609": "Applied Comb"
}

TZ = ZoneInfo(os.environ.get("TIMEZONE", "America/New_York"))


def run_auth():
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    print("\nAdd these as GitHub secrets:\n")
    print("GOOGLE_CLIENT_ID     =", creds.client_id)
    print("GOOGLE_CLIENT_SECRET =", creds.client_secret)
    print("GOOGLE_REFRESH_TOKEN =", creds.refresh_token)


def get_canvas_items(start, end):
    """Read assignments due between start and end from the Canvas calendar feed."""
    from icalendar import Calendar

    url = os.environ["CANVAS_ICS_URL"].strip().replace("webcal://", "https://")
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    cal = Calendar.from_ical(r.content)

    items = []
    for ev in cal.walk("VEVENT"):
        uid = str(ev.get("UID", ""))
        if not uid.startswith("event-assignment-"):
            continue  # skip plain calendar events; keep assignments/quizzes
        raw = ev.get("DTSTART")
        if raw is None:
            continue
        d = raw.dt
        if isinstance(d, dt.datetime):
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            due = d.astimezone(TZ)
        else:  # all-day item
            due = dt.datetime(d.year, d.month, d.day, tzinfo=TZ)
        if not (start <= due < end):
            continue

        title = str(ev.get("SUMMARY", "Untitled"))
        course = ""
        m = re.search(r"\s*\[([^\]]+)\]\s*$", title)  # Canvas adds "[COURSE]"
        if m:
            course, title = m.group(1), title[: m.start()]
        course = COURSE_NAMES.get(course, course)
        items.append({"title": title.strip(), "course": course, "due": due})
    return items


def get_tasks_service():
    creds = Credentials(
        None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )
    return build("tasks", "v1", credentials=creds)


def get_or_create_list(svc):
    for tl in svc.tasklists().list(maxResults=100).execute().get("items", []):
        if tl["title"] == LIST_NAME:
            return tl["id"]
    return svc.tasklists().insert(body={"title": LIST_NAME}).execute()["id"]


def existing_tasks(svc, list_id):
    """(title, due date) of tasks already in the list, so we never duplicate."""
    seen, token = set(), None
    while True:
        resp = svc.tasks().list(
            tasklist=list_id, showCompleted=True, showHidden=True,
            maxResults=100, pageToken=token,
        ).execute()
        for t in resp.get("items", []):
            seen.add((t.get("title"), (t.get("due") or "")[:10]))
        token = resp.get("nextPageToken")
        if not token:
            return seen


def main():
    now = dt.datetime.now(TZ)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=7)

    items = get_canvas_items(start, end)
    svc = get_tasks_service()
    list_id = get_or_create_list(svc)
    seen = existing_tasks(svc, list_id)

    added = 0
    # Latest-due first, because Google Tasks puts new tasks at the top
    for it in sorted(items, key=lambda i: i["due"], reverse=True):
        title = f"[{it['course']}] {it['title']}" if it["course"] else it["title"]
        due_date = it["due"].date().isoformat()
        if (title, due_date) in seen:
            continue
        svc.tasks().insert(
            tasklist=list_id,
            body={
                "title": title,
                # Google Tasks only stores the date, not the time
                "due": f"{due_date}T00:00:00.000Z",
            },
        ).execute()
        added += 1

    print(f"Added {added} task(s) to '{LIST_NAME}'.")


if __name__ == "__main__":
    run_auth() if "--auth" in sys.argv else main()
