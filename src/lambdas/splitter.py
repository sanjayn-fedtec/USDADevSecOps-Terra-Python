import json
import math
import os
import boto3

s3 = boto3.client("s3")
CHUNK_SIZE_BYTES = 32 * 1024 * 1024  # 32 MB per worker


def handler(event, context):
    run_id = event["run_id"]
    bucket = event["bucket"]
    input_key = event["input_key"]

    head = s3.head_object(Bucket=bucket, Key=input_key)
    file_size = head["ContentLength"]
    input_etag = head["ETag"].strip('"')
    num_chunks = max(1, math.ceil(file_size / CHUNK_SIZE_BYTES))

    chunks = []
    for i in range(num_chunks):
        start_byte = i * CHUNK_SIZE_BYTES
        end_byte = min(start_byte + CHUNK_SIZE_BYTES - 1, file_size - 1)
        chunks.append({
            "run_id": run_id,
            "bucket": bucket,
            "input_key": input_key,
            "chunk_id": i,
            "start_byte": start_byte,
            "end_byte": end_byte,
            "file_size": file_size,
            "input_etag": input_etag,
        })

    manifest_key = f"manifests/{run_id}.json"
    s3.put_object(
        Bucket=bucket,
        Key=manifest_key,
        Body=json.dumps(chunks),
        ContentType="application/json",
    )

    return {
        "run_id": run_id,
        "bucket": bucket,
        "key": manifest_key,
        "total_chunks": num_chunks,
    }
