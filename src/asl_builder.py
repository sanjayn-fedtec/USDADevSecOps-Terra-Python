import json


def build_asl(max_concurrency: int) -> str:
    return json.dumps({
        "Comment": "Mock Generator -> Splitter -> Distributed Map -> Combiner",
        "StartAt": "ResolveRunId",
        "States": {
            "ResolveRunId": {
                "Type": "Choice",
                "Choices": [
                    {
                        "And": [
                            {"Variable": "$.run_id", "IsPresent": True},
                            {"Variable": "$.run_id", "IsNull": False},
                        ],
                        "Next": "UseProvidedRunId",
                    }
                ],
                "Default": "UseExecutionName",
            },
            "UseProvidedRunId": {
                "Type": "Pass",
                "Parameters": {"run_id.$": "$.run_id", "input.$": "$"},
                "Next": "GenerateMockData",
            },
            "UseExecutionName": {
                "Type": "Pass",
                "Parameters": {"run_id.$": "$$.Execution.Name", "input.$": "$"},
                "Next": "GenerateMockData",
            },
            "GenerateMockData": {
                "Type": "Task",
                "Resource": "${aws_lambda_function.generator.arn}",
                "Parameters": {"run_id.$": "$.run_id", "input.$": "$.input"},
                "Retry": [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2.0}],
                "Next": "GenerateS3Manifest",
            },
            "GenerateS3Manifest": {
                "Type": "Task",
                "Resource": "${aws_lambda_function.splitter.arn}",
                "Retry": [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2.0}],
                "Next": "DistributedProcessChunks",
            },
            "DistributedProcessChunks": {
                "Type": "Map",
                "MaxConcurrency": max_concurrency,
                "ItemReader": {
                    "Resource": "arn:aws:states:::s3:getObject",
                    "ReaderConfig": {"InputType": "JSON"},
                    "Parameters": {"Bucket.$": "$.bucket", "Key.$": "$.key"},
                },
                "ItemProcessor": {
                    "ProcessorConfig": {"Mode": "DISTRIBUTED", "ExecutionType": "STANDARD"},
                    "StartAt": "ProcessSingleChunk",
                    "States": {
                        "ProcessSingleChunk": {
                            "Type": "Task",
                            "Resource": "${aws_lambda_function.processor.arn}",
                            "Retry": [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2.0}],
                            "Catch": [{"ErrorEquals": ["States.ALL"], "ResultPath": "$.errorInfo", "Next": "SendFailedToDLQ"}],
                            "End": True,
                        },
                        "SendFailedToDLQ": {
                            "Type": "Task",
                            "Resource": "arn:aws:states:::sqs:sendMessage",
                            "Parameters": {"QueueUrl": "${aws_sqs_queue.failed_chunks_dlq.url}", "MessageBody.$": "$"},
                            "Next": "ChunkProcessingFailed",
                        },
                        "ChunkProcessingFailed": {
                            "Type": "Fail",
                            "Error": "ChunkProcessingFailed",
                            "Cause": "Chunk processing failed after retries; details were sent to the DLQ.",
                        },
                    },
                },
                "ResultWriter": {
                    "Resource": "arn:aws:states:::s3:putObject",
                    "Parameters": {"Bucket.$": "$.bucket", "Prefix": "map-execution-results/"},
                },
                "ResultPath": "$.mapSummary",
                "Next": "CombineChunkFiles",
            },
            "CombineChunkFiles": {
                "Type": "Task",
                "Resource": "${aws_lambda_function.combiner.arn}",
                "Retry": [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2.0}],
                "End": True,
            },
        },
    })
