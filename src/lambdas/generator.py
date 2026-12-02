import json
import os
import random
import time
import uuid
import boto3
from botocore.exceptions import ClientError

s3 = boto3.client("s3")
BUCKET_NAME = os.environ["DATA_BUCKET"]
DEFAULT_SIZE_MB = int(os.environ.get("DEFAULT_MOCK_SIZE_MB", "100"))
PART_SIZE = 8 * 1024 * 1024  # 8 MB S3 multipart chunk

REGIONS = ["us-east", "us-west", "eu-central", "ap-south"]
STATUSES = ["COMPLETED", "PENDING", "REFUNDED"]


def _existing_input(input_key: str, target_size_mb: int):
    try:
        head = s3.head_object(Bucket=BUCKET_NAME, Key=input_key)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code not in {"404", "NoSuchKey", "NotFound"} and status != 404:
            raise
        return None

    metadata = head.get("Metadata", {})
    recorded_size = metadata.get("target-size-mb")
    if recorded_size is not None and int(recorded_size) != target_size_mb:
        raise ValueError(
            f"run_id already has input for {recorded_size} MB; "
            f"cannot reuse it for {target_size_mb} MB"
        )

    records_generated = metadata.get("records-generated")
    return {
        "run_id": input_key.split("/")[1],
        "bucket": BUCKET_NAME,
        "input_key": input_key,
        "bytes_generated": head["ContentLength"],
        "records_generated": int(records_generated) if records_generated is not None else None,
        "input_reused": True,
    }


def handler(event, context):
    payload = event.get("input", event)
    # Read from payload so both direct calls and Step Functions Parameters work
    target_size_mb = int(payload.get("target_size_mb", DEFAULT_SIZE_MB))
    target_bytes = target_size_mb * 1024 * 1024

    run_id = event.get("run_id")
    if run_id is None:
        run_id = payload.get("run_id")
    if run_id is None:
        run_id = f"run-{uuid.uuid4().hex[:12]}"
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string")
    input_key = f"input/{run_id}/mock_input.jsonl"
    existing = _existing_input(input_key, target_size_mb)
    if existing is not None:
        return existing

    mpu = s3.create_multipart_upload(
        Bucket=BUCKET_NAME,
        Key=input_key,
        ContentType="application/x-ndjson",
        Metadata={"target-size-mb": str(target_size_mb)},
    )

    parts = []
    part_number = 1
    buffer = bytearray()
    total_written = 0
    record_id = 1
    base_ts = int(time.time())

    try:
        while total_written < target_bytes:
            # Build a batch of 1,000 JSONL lines at a time for fast string serialization
            lines = []
            for _ in range(1000):
                rec = {
                    "id": record_id,
                    "user_id": f"user_{random.randint(10000, 99999)}",
                    "region": random.choice(REGIONS),
                    "status": random.choice(STATUSES),
                    "amount": round(random.uniform(5.0, 950.0), 2),
                    "timestamp": base_ts - random.randint(0, 86400),
                }
                lines.append(json.dumps(rec))
                record_id += 1

            payload = ("\n".join(lines) + "\n").encode("utf-8")
            buffer.extend(payload)
            total_written += len(payload)

            if len(buffer) >= PART_SIZE:
                resp = s3.upload_part(
                    Bucket=BUCKET_NAME,
                    Key=input_key,
                    PartNumber=part_number,
                    UploadId=mpu["UploadId"],
                    Body=bytes(buffer),
                )
                parts.append({"PartNumber": part_number, "ETag": resp["ETag"]})
                part_number += 1
                buffer.clear()

        if buffer or not parts:
            resp = s3.upload_part(
                Bucket=BUCKET_NAME,
                Key=input_key,
                PartNumber=part_number,
                UploadId=mpu["UploadId"],
                Body=bytes(buffer),
            )
            parts.append({"PartNumber": part_number, "ETag": resp["ETag"]})

        s3.complete_multipart_upload(
            Bucket=BUCKET_NAME,
            Key=input_key,
            UploadId=mpu["UploadId"],
            MultipartUpload={"Parts": parts},
        )
    except Exception:
        s3.abort_multipart_upload(
            Bucket=BUCKET_NAME,
            Key=input_key,
            UploadId=mpu["UploadId"],
        )
        raise

    return {
        "run_id": run_id,
        "bucket": BUCKET_NAME,
        "input_key": input_key,
        "bytes_generated": total_written,
        "records_generated": record_id - 1,
        "input_reused": False,
    }
