"""
Inbox Sentinel — an always-on, event-triggered AI agent.

Trigger: a new object landing in the S3 "inbox" bucket (an emailed .txt/.eml
export, a saved doc, a Slack export, etc.)

On every new object it, in one pass:
  1. Tags & summarizes it            (overnight tidy-up)
  2. Flags it if it looks urgent      (watcher) -> immediate SNS/email alert
  3. Checks for a stale thread match   (stale-thread nudge) -> drafts a follow-up
  4. Appends it to a live rolling brief (morning brief) -> always up to date,
     no fixed schedule required

No human ever clicks anything. S3 PUT -> Lambda -> done.
"""

import base64
import datetime as dt
import json
import os
import re
import uuid

import boto3

s3 = boto3.client("s3")
ddb = boto3.resource("dynamodb")
sns = boto3.client("sns")
ses = boto3.client("ses")
bedrock = boto3.client("bedrock-runtime")

TABLE_NAME = os.environ["TABLE_NAME"]
TOPIC_ARN = os.environ.get("ALERT_TOPIC_ARN")
DIGEST_EMAIL_FROM = os.environ.get("DIGEST_EMAIL_FROM")
DIGEST_EMAIL_TO = os.environ.get("DIGEST_EMAIL_TO")
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "anthropic.claude-haiku-4-5-20251001-v1:0")
STALE_HOURS = int(os.environ.get("STALE_HOURS", "48"))

table = ddb.Table(TABLE_NAME)


# ---------------------------------------------------------------------------
# Bedrock helpers
# ---------------------------------------------------------------------------

def call_claude(prompt: str, max_tokens: int = 500) -> str:
    """Single-shot call to Claude via Bedrock, returns plain text."""
    body = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    resp = bedrock.invoke_model(
        modelId=MODEL_ID,
        body=json.dumps(body),
        contentType="application/json",
        accept="application/json",
    )
    payload = json.loads(resp["body"].read())
    return "".join(block.get("text", "") for block in payload.get("content", []))


def analyze_item(text: str) -> dict:
    """One Bedrock call that returns tags, summary, urgency, and a thread key.

    Asking for strict JSON keeps this to a single round trip instead of four.
    """
    prompt = f"""You are triaging one incoming item for a personal inbox agent.
Return ONLY a JSON object (no markdown fences, no preamble) with these keys:
- "summary": one sentence summary
- "tags": array of 1-4 short lowercase tags (e.g. "billing", "recruiting", "family")
- "is_urgent": boolean, true only if this needs attention within the hour
  (e.g. outage, angry customer, time-sensitive deadline, safety issue)
- "urgency_reason": short string, empty if not urgent
- "thread_key": a short stable string identifying the conversation/thread this
  belongs to (e.g. sender email or subject line, lowercased, no punctuation),
  so follow-up messages on the same topic can be matched later
- "needs_reply": boolean, true if this looks like it's awaiting a response from me

Item content:
---
{text[:6000]}
---
"""
    raw = call_claude(prompt, max_tokens=400)
    raw = re.sub(r"^```(json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Fail safe: still produce a usable record instead of crashing the pipeline
        return {
            "summary": text[:200],
            "tags": ["unsorted"],
            "is_urgent": False,
            "urgency_reason": "",
            "thread_key": "unmatched-" + uuid.uuid4().hex[:8],
            "needs_reply": False,
        }


def draft_followup(thread_history_summary: str, latest_summary: str) -> str:
    prompt = f"""A thread has gone quiet and may need a nudge.
Prior context: {thread_history_summary}
Latest item: {latest_summary}

Draft a short, friendly follow-up message (3-5 sentences) I could send to move
this forward. Return only the message text."""
    return call_claude(prompt, max_tokens=250)


# ---------------------------------------------------------------------------
# DynamoDB helpers (single-table: PK = thread_key or "DIGEST", SK = timestamp)
# ---------------------------------------------------------------------------

def get_thread(thread_key: str):
    resp = table.get_item(Key={"pk": f"THREAD#{thread_key}", "sk": "META"})
    return resp.get("Item")


def upsert_thread(thread_key: str, summary: str, needs_reply: bool):
    now = dt.datetime.utcnow().isoformat()
    table.put_item(
        Item={
            "pk": f"THREAD#{thread_key}",
            "sk": "META",
            "last_seen": now,
            "last_summary": summary,
            "needs_reply": needs_reply,
        }
    )


def append_to_digest(entry: dict):
    now = dt.datetime.utcnow()
    day_key = now.strftime("%Y-%m-%d")
    table.put_item(
        Item={
            "pk": f"DIGEST#{day_key}",
            "sk": now.isoformat() + "#" + uuid.uuid4().hex[:6],
            **entry,
        }
    )


# ---------------------------------------------------------------------------
# Alerting
# ---------------------------------------------------------------------------

def send_alert(subject: str, message: str):
    if TOPIC_ARN:
        sns.publish(TopicArn=TOPIC_ARN, Subject=subject[:100], Message=message)


def send_email(subject: str, body: str):
    if DIGEST_EMAIL_FROM and DIGEST_EMAIL_TO:
        ses.send_email(
            Source=DIGEST_EMAIL_FROM,
            Destination={"ToAddresses": [DIGEST_EMAIL_TO]},
            Message={
                "Subject": {"Data": subject},
                "Body": {"Text": {"Data": body}},
            },
        )


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

def handler(event, context):
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]

        obj = s3.get_object(Bucket=bucket, Key=key)
        raw_bytes = obj["Body"].read()
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            text = base64.b64encode(raw_bytes).decode("ascii")[:4000]

        analysis = analyze_item(text)
        thread_key = analysis["thread_key"]
        summary = analysis["summary"]

        # --- 1. tidy-up: tag & summarize is already done in `analysis` ---

        # --- 2. watcher: alert immediately if urgent ---
        if analysis.get("is_urgent"):
            send_alert(
                subject=f"[Inbox Sentinel] Urgent: {summary[:60]}",
                message=f"{summary}\n\nReason: {analysis.get('urgency_reason')}\nSource: s3://{bucket}/{key}",
            )

        # --- 3. stale-thread nudge ---
        followup_draft = None
        existing = get_thread(thread_key)
        if existing:
            last_seen = dt.datetime.fromisoformat(existing["last_seen"])
            hours_quiet = (dt.datetime.utcnow() - last_seen).total_seconds() / 3600
            if existing.get("needs_reply") and hours_quiet >= STALE_HOURS:
                followup_draft = draft_followup(existing.get("last_summary", ""), summary)
                send_alert(
                    subject=f"[Inbox Sentinel] Stale thread: {thread_key}",
                    message=f"This thread has been quiet {int(hours_quiet)}h.\n\nDraft follow-up:\n{followup_draft}",
                )
        upsert_thread(thread_key, summary, analysis.get("needs_reply", False))

        # --- 4. rolling morning-brief digest ---
        digest_entry = {
            "source_key": key,
            "summary": summary,
            "tags": analysis.get("tags", []),
            "is_urgent": analysis.get("is_urgent", False),
            "thread_key": thread_key,
            "followup_draft": followup_draft,
        }
        append_to_digest(digest_entry)

        results.append(digest_entry)

    return {"statusCode": 200, "body": json.dumps(results)}
