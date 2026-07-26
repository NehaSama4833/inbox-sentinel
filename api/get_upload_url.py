import json
import os
import uuid

import boto3

s3 = boto3.client("s3")
BUCKET = os.environ["INBOX_BUCKET"]

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
}


def handler(event, context):
    body = json.loads(event.get("body") or "{}")
    filename = body.get("filename", "upload.txt")
    safe_name = "".join(c for c in filename if c.isalnum() or c in "._-") or "upload.txt"
    key = f"web-uploads/{uuid.uuid4().hex[:8]}-{safe_name}"

    url = s3.generate_presigned_url(
        "put_object",
        Params={"Bucket": BUCKET, "Key": key},
        ExpiresIn=300,
    )

    return {
        "statusCode": 200,
        "headers": CORS_HEADERS,
        "body": json.dumps({"uploadUrl": url, "key": key}),
    }
