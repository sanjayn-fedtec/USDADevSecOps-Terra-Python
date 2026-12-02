import json
import os
import time
import boto3
from botocore.exceptions import ClientError

s3 = boto3.client("s3")
ddb = boto3.client("dynamodb")
CHECKPOINT_TABLE = os.environ["CHECKPOINT_TABLE"]
LOOKAHEAD_BYTES = 4096
CHECKPOINT_RETENTION_SECONDS = 3 * 24 * 60 * 60


def _object_exists(bucket, key):
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in {"404", "NoSuchKey", "NotFound"} or status == 404:
            return False
        raise
    return True


def handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    run_id = event["run_id"]
    chunk_id = event["chunk_id"]
    start_byte = event["start_byte"]
    end_byte = event["end_byte"]
    file_size = event["file_size"]
    input_etag = event["input_etag"]
    output_key = f"chunks/{run_id}/part-{chunk_id:05d}.jsonl"

    checkpoint_key = {
        "run_id": {"S": run_id},
        "chunk_id": {"S": str(chunk_id)},
    }
    checkpoint = ddb.get_item(
        TableName=CHECKPOINT_TABLE,
        Key=checkpoint_key,
        ConsistentRead=True,
    ).get("Item")
    if (
        checkpoint
        and checkpoint.get("status", {}).get("S") == "COMPLETED"
        and checkpoint.get("input_etag", {}).get("S") == input_etag
        and checkpoint.get("output_key", {}).get("S") == output_key
        and _object_exists(bucket, output_key)
    ):
        return {
            "chunk_id": chunk_id,
            "output_key": output_key,
            "records_processed": int(checkpoint["records_processed"]["N"]),
            "resumed": True,
        }

    # Fetch slightly past end_byte so we can finish the last partial JSON line
    fetch_end = min(end_byte + LOOKAHEAD_BYTES, file_size - 1)
    resp = s3.get_object(
        Bucket=bucket,
        Key=input_key,
        Range=f"bytes={start_byte}-{fetch_end}",
    )
    raw_bytes = resp["Body"].read()

    # If not the very first chunk, skip partial line before the first newline
    offset = 0
    if start_byte > 0:
        first_nl = raw_bytes.find(b"\n")
        if first_nl == -1:
            raise ValueError(f"No complete JSONL record found at start of chunk {chunk_id}")
        offset = first_nl + 1

    # Trim at the first newline on or after the chunk's nominal end_byte
    nominal_len = (end_byte - start_byte) + 1
    if fetch_end < file_size - 1:
        end_nl = raw_bytes.find(b"\n", nominal_len - 1)
        if end_nl == -1:
            raise ValueError(f"No complete JSONL record found at end of chunk {chunk_id}")
        slice_end = end_nl + 1
    else:
        slice_end = len(raw_bytes)

    lines = raw_bytes[offset:slice_end].decode("utf-8").splitlines()

    # Transform records and write chunk output as JSONL
    output_lines = []
    for line in lines:
        if not line.strip():
            continue
        rec = json.loads(line)
        rec["tax"] = round(rec["amount"] * 0.08, 2)
        rec["total_with_tax"] = round(rec["amount"] + rec["tax"], 2)
        output_lines.append(json.dumps(rec))

    s3.put_object(
        Bucket=bucket,
        Key=output_key,
        Body=("\n".join(output_lines) + "\n").encode("utf-8"),
        ContentType="application/x-ndjson",
    )
    ddb.put_item(
        TableName=CHECKPOINT_TABLE,
        Item={
            **checkpoint_key,
            "status": {"S": "COMPLETED"},
            "input_etag": {"S": input_etag},
            "output_key": {"S": output_key},
            "records_processed": {"N": str(len(output_lines))},
            "expires_at": {"N": str(int(time.time()) + CHECKPOINT_RETENTION_SECONDS)},
        },
    )

    return {
        "chunk_id": chunk_id,
        "output_key": output_key,
        "records_processed": len(output_lines),
        "resumed": False,
    }
