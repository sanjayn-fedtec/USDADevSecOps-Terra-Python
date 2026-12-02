import json


def _assume_policy(service: str) -> str:
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Action": "sts:AssumeRole", "Principal": {"Service": service}, "Effect": "Allow"}],
    })


def build_iam_resources(names: dict, prefix: str) -> dict:
    bucket_arn = "${aws_s3_bucket.pipeline_data.arn}"
    return {
        "aws_iam_role": {
            "lambda_role": {"name": names["lambda_role"], "assume_role_policy": _assume_policy("lambda.amazonaws.com")},
            "sfn_role": {"name": names["sfn_role"], "assume_role_policy": _assume_policy("states.amazonaws.com")},
            "eb_sfn_role": {"name": names["eb_role"], "assume_role_policy": _assume_policy("events.amazonaws.com")},
        },
        "aws_iam_role_policy_attachment": {
            "lambda_logs": {
                "role": "${aws_iam_role.lambda_role.name}",
                "policy_arn": "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
            }
        },
        "aws_iam_role_policy": {
            "lambda_s3": {
                "name": f"{prefix}-lambda-s3",
                "role": "${aws_iam_role.lambda_role.id}",
                "policy": json.dumps({
                    "Version": "2012-10-17",
                    "Statement": [
                        {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:ListBucketMultipartUploads"], "Resource": bucket_arn},
                        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"], "Resource": f"{bucket_arn}/*"},
                    ],
                }),
            },
            "lambda_checkpoints": {
                "name": f"{prefix}-lambda-checkpoints",
                "role": "${aws_iam_role.lambda_role.id}",
                "policy": json.dumps({
                    "Version": "2012-10-17",
                    "Statement": [{
                        "Effect": "Allow",
                        "Action": ["dynamodb:GetItem", "dynamodb:PutItem"],
                        "Resource": "${aws_dynamodb_table.chunk_checkpoints.arn}",
                    }],
                }),
            },
            "sfn_exec": {
                "name": f"{prefix}-sfn-exec",
                "role": "${aws_iam_role.sfn_role.id}",
                "policy": json.dumps({
                    "Version": "2012-10-17",
                    "Statement": [
                        {"Effect": "Allow", "Action": ["lambda:InvokeFunction"], "Resource": "*"},
                        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"], "Resource": [bucket_arn, f"{bucket_arn}/*"]},
                        {"Effect": "Allow", "Action": ["sqs:SendMessage"], "Resource": "${aws_sqs_queue.failed_chunks_dlq.arn}"},
                        {"Effect": "Allow", "Action": ["states:StartExecution", "states:DescribeExecution", "states:StopExecution"], "Resource": "*"},
                        {"Effect": "Allow", "Action": ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery", "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"], "Resource": "*"},
                    ],
                }),
            },
            "eb_start": {
                "name": f"{prefix}-eb-start",
                "role": "${aws_iam_role.eb_sfn_role.id}",
                "policy": json.dumps({
                    "Version": "2012-10-17",
                    "Statement": [{"Effect": "Allow", "Action": ["states:StartExecution"], "Resource": "${aws_sfn_state_machine.chunk_pipeline.arn}"}],
                }),
            },
        },
    }
