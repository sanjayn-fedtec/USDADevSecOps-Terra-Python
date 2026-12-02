import json
from pathlib import Path
from asl_builder import build_asl
from iam_builder import build_iam_resources


def generate_terraform_json(cfg: dict, build_dir: Path) -> None:
    names, prefix = cfg["names"], cfg["prefix"]
    lambdas_meta = [
        {"id": "generator", "memory": 512, "timeout": 900},
        {"id": "splitter", "memory": 256, "timeout": 60},
        {"id": "processor", "memory": 1024, "timeout": 300},
        {"id": "combiner", "memory": 512, "timeout": 900},
    ]

    resources = build_iam_resources(names, prefix)
    resources.update({
        "aws_s3_bucket": {"pipeline_data": {"bucket_prefix": names["s3_bucket_prefix"], "force_destroy": True}},
        "aws_s3_bucket_lifecycle_configuration": {
            "cleanup": {
                "bucket": "${aws_s3_bucket.pipeline_data.id}",
                "rule": [
                    {"id": "abort-mpu", "status": "Enabled", "filter": {}, "abort_incomplete_multipart_upload": {"days_after_initiation": 1}},
                    {"id": "expire-chunks", "status": "Enabled", "filter": {"prefix": "chunks/"}, "expiration": {"days": 3}},
                    {"id": "expire-inputs", "status": "Enabled", "filter": {"prefix": "input/"}, "expiration": {"days": 3}},
                ],
            }
        },
        "aws_sqs_queue": {"failed_chunks_dlq": {"name": names["dlq_queue"], "message_retention_seconds": 1209600}},
        "aws_dynamodb_table": {
            "chunk_checkpoints": {
                "name": names["checkpoint_table"],
                "billing_mode": "PAY_PER_REQUEST",
                "hash_key": "run_id",
                "range_key": "chunk_id",
                "attribute": [
                    {"name": "run_id", "type": "S"},
                    {"name": "chunk_id", "type": "S"},
                ],
                "ttl": {"attribute_name": "expires_at", "enabled": True},
            }
        },
        "aws_cloudwatch_log_group": {"sfn_logs": {"name": names["log_group"], "retention_in_days": 14}},
        "aws_lambda_function": {},
        "aws_sfn_state_machine": {
            "chunk_pipeline": {
                "name": names["state_machine"],
                "role_arn": "${aws_iam_role.sfn_role.arn}",
                "definition": build_asl(cfg["max_concurrency"]),
                "logging_configuration": {"log_destination": "${aws_cloudwatch_log_group.sfn_logs.arn}:*", "include_execution_data": True, "level": "ERROR"},
            }
        },
        "aws_cloudwatch_event_rule": {"pipeline_schedule": {"name": names["eventbridge_rule"], "schedule_expression": cfg["schedule_expression"]}},
        "aws_cloudwatch_event_target": {
            "sfn_target": {
                "rule": "${aws_cloudwatch_event_rule.pipeline_schedule.name}",
                "arn": "${aws_sfn_state_machine.chunk_pipeline.arn}",
                "role_arn": "${aws_iam_role.eb_sfn_role.arn}",
            }
        },
    })

    for fn in lambdas_meta:
        fid = fn["id"]
        resources["aws_lambda_function"][fid] = {
            "function_name": names["lambdas"][fid],
            "role": "${aws_iam_role.lambda_role.arn}",
            "handler": f"{fid}.handler",
            "runtime": "python3.12",
            "filename": f"{fid}.zip",
            "source_code_hash": f"${{filebase64sha256(\"{fid}.zip\")}}",
            "memory_size": fn["memory"],
            "timeout": fn["timeout"],
            "environment": {"variables": {
                "DATA_BUCKET": "${aws_s3_bucket.pipeline_data.id}",
                "DEFAULT_MOCK_SIZE_MB": str(cfg["default_mock_size_mb"]),
                **({"CHECKPOINT_TABLE": names["checkpoint_table"]} if fid == "processor" else {}),
            }},
        }

    tf_config = {
        "terraform": {"required_providers": {"aws": {"source": "hashicorp/aws", "version": "~> 5.0"}}},
        "provider": {"aws": {"region": cfg["aws_region"], "default_tags": {"tags": {"Project": cfg["project_name"], "Environment": cfg["environment"]}}}},
        "resource": resources,
        "output": {
            "s3_bucket_name": {"value": "${aws_s3_bucket.pipeline_data.id}"},
            "state_machine_arn": {"value": "${aws_sfn_state_machine.chunk_pipeline.arn}"},
            "dlq_url": {"value": "${aws_sqs_queue.failed_chunks_dlq.url}"},
        },
    }
    with open(build_dir / "main.tf.json", "w") as f:
        json.dump(tf_config, f, indent=2)
