import datetime
import json
import os

import boto3
from boto3.dynamodb.conditions import Key

ddb = boto3.resource("dynamodb")
table = ddb.Table(os.environ["TABLE_NAME"])

CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
}


def handler(event, context):
    items = []
    for i in range(3):  # today + previous 2 days
        day = (datetime.datetime.utcnow() - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        resp = table.query(KeyConditionExpression=Key("pk").eq(f"DIGEST#{day}"))
        items.extend(resp.get("Items", []))

    items.sort(key=lambda x: x.get("sk", ""), reverse=True)

    return {
        "statusCode": 200,
        "headers": CORS_HEADERS,
        "body": json.dumps(items[:100], default=str),
    }
