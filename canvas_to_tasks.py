"""
Canvas -> Google Tasks weekly sync.

One-time setup (run on your own computer):
    pip install requests google-api-python-client google-auth-oauthlib
    python canvas_to_tasks.py --auth      # prints the Google secrets you need

Weekly run (GitHub Actions does this for you):
    python canvas_to_tasks.py

Environment variables:
    CANVAS_URL            e.g. https://yourschool.instructure.com
    CANVAS_TOKEN          Canvas access token
    GOOGLE_CLIENT_ID
    GOOGLE_CLIENT_SECRET
    GOOGLE_REFRESH_TOKEN
    TIMEZONE              optional, default America/New_York
"""
import os
import sys
import datetime as dt
from zoneinfo import ZoneInfo

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/tasks"]
LIST_NAME = "Canvas"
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
    base = os.environ["CANVAS_URL"].rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ['CANVAS_TOKEN']}"}
    url = f"{base}/api/v1/planner/items"
    params = {
        "start_date": start.astimezone(dt.timezone.utc).isoformat(),
        "end_date": end.astimezone(dt.timezone.utc).isoformat(),
        "per_page": 100,
    }
    items = []
    while url:
        r = requests.get(url, headers=headers, params=params, timeout=30)
        r.raise_for_status()
        items.extend(r.json())
        url = r.links.get("next", {}).get("url")
        params = None  # the "next" link already includes them
    return base, items


def is_done(item):
    override = item.get("planner_override") or {}
    if override.get("marked_complete"):
        return True
    subs = item.get("submissions")
    if isinstance(subs, dict) and (subs.get("submitted") or subs.get("excused")):
        return True
    return False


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


def existing_links(svc, list_id):
    """Links already in the list (including completed), so we never duplicate."""
    seen, token = set(), None
    while True:
        resp = svc.tasks().list(
            tasklist=list_id, showCompleted=True, showHidden=True,
            maxResults=100, pageToken=token,
        ).execute()
        for t in resp.get("items", []):
            seen.add((t.get("notes") or "").strip().split("\n")[-1])
        token = resp.get("nextPageToken")
        if not token:
            return seen


def main():
    now = dt.datetime.now(TZ)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=7)

    base, items = get_canvas_items(start, end)
    svc = get_tasks_service()
    list_id = get_or_create_list(svc)
    seen = existing_links(svc, list_id)

    added = 0
    for item in items:
        if is_done(item):
            continue
        p = item.get("plannable", {})
        due_raw = p.get("due_at") or item.get("plannable_date")
        if not due_raw:
            continue
        due = dt.datetime.fromisoformat(due_raw.replace("Z", "+00:00")).astimezone(TZ)
        link = base + item["html_url"] if item.get("html_url", "").startswith("/") else item.get("html_url", "")
        if link in seen:
            continue

        course = item.get("context_name", "")
        title = f"[{course}] {p.get('title', 'Untitled')}" if course else p.get("title", "Untitled")
        notes = f"Due {due.strftime('%a %b %d, %I:%M %p')}\n{link}"
        svc.tasks().insert(
            tasklist=list_id,
            body={
                "title": title,
                "notes": notes,
                # Google Tasks only stores the date, not the time
                "due": f"{due.date().isoformat()}T00:00:00.000Z",
            },
        ).execute()
        added += 1

    print(f"Added {added} task(s) to '{LIST_NAME}'.")


if __name__ == "__main__":
    run_auth() if "--auth" in sys.argv else main()
