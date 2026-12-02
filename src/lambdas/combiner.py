import os
import boto3

s3 = boto3.client("s3")
BUCKET_NAME = os.environ["DATA_BUCKET"]
MIN_PART_SIZE = 8 * 1024 * 1024  # 8 MB (S3 requires >= 5 MB per part except the last)


def handler(event, context):
    run_id = event["run_id"]
    final_key = f"combined/{run_id}/final_output.jsonl"
    total_chunks = int(event["total_chunks"])
    if total_chunks < 1:
        raise ValueError("total_chunks must be at least one")
    chunk_keys = [
        f"chunks/{run_id}/part-{chunk_id:05d}.jsonl"
        for chunk_id in range(total_chunks)
    ]

    mpu = s3.create_multipart_upload(
        Bucket=BUCKET_NAME,
        Key=final_key,
        ContentType="application/x-ndjson",
    )

    parts = []
    part_number = 1
    buffer = bytearray()

    try:
        for key in chunk_keys:
            body = s3.get_object(Bucket=BUCKET_NAME, Key=key)["Body"]
            for chunk in body.iter_chunks(chunk_size=1024 * 1024):  # 1 MB stream read
                buffer.extend(chunk)
                if len(buffer) >= MIN_PART_SIZE:
                    resp = s3.upload_part(
                        Bucket=BUCKET_NAME,
                        Key=final_key,
                        PartNumber=part_number,
                        UploadId=mpu["UploadId"],
                        Body=bytes(buffer),
                    )
                    parts.append({"PartNumber": part_number, "ETag": resp["ETag"]})
                    part_number += 1
                    buffer.clear()

        # Upload remaining bytes as the final part (allowed to be < 5 MB)
        if buffer or not parts:
            resp = s3.upload_part(
                Bucket=BUCKET_NAME,
                Key=final_key,
                PartNumber=part_number,
                UploadId=mpu["UploadId"],
                Body=bytes(buffer),
            )
            parts.append({"PartNumber": part_number, "ETag": resp["ETag"]})

        s3.complete_multipart_upload(
            Bucket=BUCKET_NAME,
            Key=final_key,
            UploadId=mpu["UploadId"],
            MultipartUpload={"Parts": parts},
        )
    except Exception:
        s3.abort_multipart_upload(
            Bucket=BUCKET_NAME,
            Key=final_key,
            UploadId=mpu["UploadId"],
        )
        raise

    return {
        "status": "COMBINED_SUCCESS",
        "bucket": BUCKET_NAME,
        "final_key": final_key,
        "files_merged": len(chunk_keys),
    }
