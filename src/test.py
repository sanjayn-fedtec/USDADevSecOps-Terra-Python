import argparse
import json
import subprocess
import time
import uuid
from pathlib import Path
import boto3


def get_tf_outputs(build_dir: Path) -> dict:
    """Reads Terraform outputs (state_machine_arn, s3_bucket_name, dlq_url) from build_dir."""
    if not build_dir.exists():
        raise FileNotFoundError(f"Build directory not found: {build_dir}. Run deploy.py first.")

    res = subprocess.run(
        ["terraform", "output", "-json"],
        cwd=build_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    raw = json.loads(res.stdout)
    return {k: v["value"] for k, v in raw.items()}


def run_pipeline_test(
    region: str,
    state_machine_arn: str,
    size_mb: int,
    run_id: str | None = None,
    poll_interval: int = 5,
) -> dict:
    """Starts Step Functions execution and polls until SUCCEEDED or FAILED."""
    run_id = run_id or f"test-{uuid.uuid4().hex[:12]}"
    print(f"Run ID: {run_id}")
    sfn = boto3.client("stepfunctions", region_name=region)

    execution_input = {"target_size_mb": size_mb, "run_id": run_id}
    start_resp = sfn.start_execution(
        stateMachineArn=state_machine_arn,
        input=json.dumps(execution_input),
    )
    exec_arn = start_resp["executionArn"]
    print(f"Started execution ({size_mb} MB target): {exec_arn}")

    start_time = time.time()
    while True:
        desc = sfn.describe_execution(executionArn=exec_arn)
        status = desc["status"]
        elapsed = int(time.time() - start_time)

        if status == "RUNNING":
            print(f"[{elapsed}s] Status: RUNNING...")
            time.sleep(poll_interval)
            continue

        print(f"[{elapsed}s] Finished with status: {status}")
        if status != "SUCCEEDED":
            raise RuntimeError(f"Execution failed ({status}): {desc.get('cause', desc)}")

        return json.loads(desc["output"])


def verify_s3_output(region: str, bucket: str, final_key: str, dlq_url: str) -> None:
    """Verifies the combined output file in S3 and checks if any chunks landed in the DLQ."""
    s3 = boto3.client("s3", region_name=region)
    sqs = boto3.client("sqs", region_name=region)

    head = s3.head_object(Bucket=bucket, Key=final_key)
    size_mb = head["ContentLength"] / (1024 * 1024)
    print(f"Verified S3 output: s3://{bucket}/{final_key} ({size_mb:.2f} MB)")

    # Read the first line to confirm valid JSONL output
    sample = s3.get_object(Bucket=bucket, Key=final_key, Range="bytes=0-1023")["Body"].read()
    first_line = sample.decode("utf-8", errors="ignore").splitlines()[0]
    print(f"Sample output record: {first_line}")

    # Check SQS DLQ for any failed chunks
    attrs = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"])
    dlq_count = int(attrs["Attributes"].get("ApproximateNumberOfMessages", 0))
    print(f"Failed chunks in DLQ: {dlq_count}")


def main() -> None:
    parser = argparse.ArgumentParser(description="End-to-end test runner for chunked AWS pipeline")
    parser.add_argument("--config", default="config.json", help="Path to JSON config file")
    parser.add_argument("--project", help="Override project_name")
    parser.add_argument("--env", help="Override environment (e.g., dev, prod)")
    parser.add_argument("--size-mb", type=int, default=10, help="Mock input size in MB (e.g., 10 or 8192)")
    parser.add_argument("--run-id", help="Stable run ID; reuse it to resume completed chunks after a failure")
    args = parser.parse_args()

    cfg = json.loads(Path(args.config).read_text()) if Path(args.config).exists() else {}
    proj = args.project or cfg.get("project_name", "chunk-pipeline")
    env = args.env or cfg.get("environment", "dev")
    region = cfg.get("aws_region", "us-east-1")

    build_dir = Path("build") / f"{proj}-{env}"
    outputs = get_tf_outputs(build_dir)

    result = run_pipeline_test(
        region=region,
        state_machine_arn=outputs["state_machine_arn"],
        size_mb=args.size_mb,
        run_id=args.run_id,
    )

    verify_s3_output(
        region=region,
        bucket=result["bucket"],
        final_key=result["final_key"],
        dlq_url=outputs["dlq_url"],
    )


if __name__ == "__main__":
    main()
