"""
Gmail Poller — runs on a schedule (every 5 min), checks your Gmail for new
messages, and drops each new one into the same S3 inbox bucket that
Inbox Sentinel already watches. This means zero changes were needed to the
main agent — it just sees "a new file arrived" the same way it always did.

Uses only Python's built-in libraries (no google-api-python-client) to avoid
Lambda packaging headaches.
"""

import base64
import json
import os
import urllib.parse
import urllib.request
import datetime

import boto3

ddb = boto3.resource("dynamodb")
secrets = boto3.client("secretsmanager")
s3 = boto3.client("s3")

TABLE_NAME = os.environ["TABLE_NAME"]
INBOX_BUCKET = os.environ["INBOX_BUCKET"]
SECRET_NAME = os.environ["GMAIL_SECRET_NAME"]

table = ddb.Table(TABLE_NAME)

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"


def http_json(url, data=None, headers=None, method=None):
    headers = headers or {}
    if data is not None:
        data = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def get_access_token(creds: dict) -> str:
    resp = http_json(TOKEN_URL, data={
        "client_id": creds["client_id"],
        "client_secret": creds["client_secret"],
        "refresh_token": creds["refresh_token"],
        "grant_type": "refresh_token",
    })
    return resp["access_token"]


def gmail_get(path: str, access_token: str, params: dict = None):
    url = f"{GMAIL_API}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return http_json(url, headers={"Authorization": f"Bearer {access_token}"})


def decode_b64url(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="ignore")


def extract_body(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and "data" in payload.get("body", {}):
        return decode_b64url(payload["body"]["data"])
    for part in payload.get("parts", []) or []:
        text = extract_body(part)
        if text:
            return text
    return ""


def header_value(headers: list, name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def already_processed(msg_id: str) -> bool:
    resp = table.get_item(Key={"pk": "GMAIL_PROCESSED", "sk": msg_id})
    return "Item" in resp


def mark_processed(msg_id: str):
    table.put_item(Item={"pk": "GMAIL_PROCESSED", "sk": msg_id,
                          "processed_at": datetime.datetime.utcnow().isoformat()})


def get_last_poll_epoch() -> int:
    resp = table.get_item(Key={"pk": "GMAIL_STATE", "sk": "META"})
    item = resp.get("Item")
    if item:
        return int(item["last_poll_epoch"])
    # first run: look back 1 hour
    return int(datetime.datetime.utcnow().timestamp()) - 3600


def set_last_poll_epoch(epoch: int):
    table.put_item(Item={"pk": "GMAIL_STATE", "sk": "META", "last_poll_epoch": epoch})


def handler(event, context):
    secret = json.loads(secrets.get_secret_value(SecretId=SECRET_NAME)["SecretString"])
    access_token = get_access_token(secret)

    since_epoch = get_last_poll_epoch() - 300  # 5 min overlap buffer, dedupe handles repeats
    now_epoch = int(datetime.datetime.utcnow().timestamp())

    listing = gmail_get("/messages", access_token, params={
        "q": f"after:{since_epoch}",
        "maxResults": 25,
    })

    new_count = 0
    for m in listing.get("messages", []):
        msg_id = m["id"]
        if already_processed(msg_id):
            continue

        full = gmail_get(f"/messages/{msg_id}", access_token, params={"format": "full"})
        headers = full.get("payload", {}).get("headers", [])
        subject = header_value(headers, "Subject") or "(no subject)"
        sender = header_value(headers, "From") or "(unknown sender)"
        body = extract_body(full.get("payload", {})) or full.get("snippet", "")

        content = f"From: {sender}\nSubject: {subject}\n\n{body}"

        s3.put_object(
            Bucket=INBOX_BUCKET,
            Key=f"gmail/{msg_id}.txt",
            Body=content.encode("utf-8"),
            ContentType="text/plain",
        )
        mark_processed(msg_id)
        new_count += 1

    set_last_poll_epoch(now_epoch)
    return {"statusCode": 200, "body": json.dumps({"new_emails": new_count})}
