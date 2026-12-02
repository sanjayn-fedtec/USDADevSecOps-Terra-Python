import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from botocore.exceptions import ClientError

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from asl_builder import build_asl
from tf_builder import generate_terraform_json


def not_found(operation):
    return ClientError(
        {
            "Error": {"Code": "404", "Message": "Not found"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        operation,
    )


class FakeDynamoDB:
    def __init__(self):
        self.item = None

    def get_item(self, **kwargs):
        return {"Item": self.item} if self.item is not None else {}

    def put_item(self, **kwargs):
        self.item = kwargs["Item"]


class FakeProcessorS3:
    def __init__(self, source):
        self.source = source
        self.objects = {}
        self.get_calls = 0
        self.put_calls = 0

    def head_object(self, Bucket, Key):
        if Key in self.objects:
            return {"ContentLength": len(self.objects[Key])}
        raise not_found("HeadObject")

    def get_object(self, Bucket, Key, Range):
        self.get_calls += 1
        return {"Body": io.BytesIO(self.source)}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.put_calls += 1
        self.objects[Key] = Body


class FakeStreamingBody:
    def __init__(self, value):
        self.value = value

    def iter_chunks(self, chunk_size):
        yield self.value


class FakeCombinerS3:
    def __init__(self):
        self.objects = {
            "chunks/run-2/part-00000.jsonl": b'{"id":1}\n',
            "chunks/run-2/part-00001.jsonl": b'{"id":2}\n',
            "chunks/run-2/part-00002.jsonl": b'{"id":stale}\n',
        }
        self.read_keys = []
        self.uploaded_parts = []

    def create_multipart_upload(self, **kwargs):
        return {"UploadId": "upload-1"}

    def get_object(self, Bucket, Key):
        self.read_keys.append(Key)
        if Key not in self.objects:
            raise not_found("GetObject")
        return {"Body": FakeStreamingBody(self.objects[Key])}

    def upload_part(self, **kwargs):
        self.uploaded_parts.append(kwargs["Body"])
        return {"ETag": f"etag-{kwargs['PartNumber']}"}

    def complete_multipart_upload(self, **kwargs):
        return {}


class FakeExistingInputS3:
    def __init__(self, target_size_mb):
        self.target_size_mb = target_size_mb

    def head_object(self, Bucket, Key):
        return {
            "ContentLength": 1024,
            "Metadata": {"target-size-mb": str(self.target_size_mb)},
        }

    def create_multipart_upload(self, **kwargs):
        raise AssertionError("Existing input should be reused")


class ResumableProcessorTests(unittest.TestCase):
    def setUp(self):
        self.source = b'{"id":1,"amount":10.0}\n{"id":2,"amount":20.0}\n'
        self.s3 = FakeProcessorS3(self.source)
        self.ddb = FakeDynamoDB()
        clients = {"s3": self.s3, "dynamodb": self.ddb}
        with patch.dict(
            os.environ,
            {"DATA_BUCKET": "test-bucket", "CHECKPOINT_TABLE": "test-checkpoints"},
        ), patch("boto3.client", side_effect=lambda name, **kwargs: clients[name]):
            self.processor = importlib.reload(importlib.import_module("lambdas.processor"))

        self.event = {
            "bucket": "test-bucket",
            "input_key": "input/run-1/mock_input.jsonl",
            "run_id": "run-1",
            "chunk_id": 0,
            "start_byte": 0,
            "end_byte": len(self.source) - 1,
            "file_size": len(self.source),
            "input_etag": "source-v1",
        }

    def test_completed_chunk_is_skipped_when_output_exists(self):
        first = self.processor.handler(self.event, None)
        second = self.processor.handler(self.event, None)

        self.assertFalse(first["resumed"])
        self.assertTrue(second["resumed"])
        self.assertEqual(self.s3.get_calls, 1)
        self.assertEqual(self.s3.put_calls, 1)
        self.assertEqual(self.ddb.item["status"]["S"], "COMPLETED")

    def test_missing_output_is_rebuilt_instead_of_skipped(self):
        self.processor.handler(self.event, None)
        self.s3.objects.clear()

        result = self.processor.handler(self.event, None)

        self.assertFalse(result["resumed"])
        self.assertEqual(self.s3.get_calls, 2)
        self.assertEqual(self.s3.put_calls, 2)

    def test_changed_input_etag_invalidates_completed_checkpoint(self):
        self.processor.handler(self.event, None)
        changed_event = {**self.event, "input_etag": "source-v2"}

        result = self.processor.handler(changed_event, None)

        self.assertFalse(result["resumed"])
        self.assertEqual(self.s3.get_calls, 2)
        self.assertEqual(self.s3.put_calls, 2)


class GeneratorIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeExistingInputS3(target_size_mb=10)
        with patch.dict(os.environ, {"DATA_BUCKET": "test-bucket"}), patch(
            "boto3.client", return_value=self.s3
        ):
            self.generator = importlib.reload(importlib.import_module("lambdas.generator"))

    def test_existing_input_is_reused_for_same_run_and_size(self):
        result = self.generator.handler(
            {"run_id": "run-1", "input": {"target_size_mb": 10}},
            None,
        )

        self.assertEqual(result["input_key"], "input/run-1/mock_input.jsonl")
        self.assertTrue(result["input_reused"])

    def test_existing_run_id_rejects_different_input_size(self):
        with self.assertRaisesRegex(ValueError, "cannot reuse it"):
            self.generator.handler(
                {"run_id": "run-1", "input": {"target_size_mb": 20}},
                None,
            )


class PipelineDefinitionTests(unittest.TestCase):
    def test_failed_chunk_is_sent_to_dlq_then_fails_map_item(self):
        definition = json.loads(build_asl(10))
        item_states = definition["States"]["DistributedProcessChunks"]["ItemProcessor"]["States"]

        self.assertEqual(
            item_states["SendFailedToDLQ"]["Next"],
            "ChunkProcessingFailed",
        )
        self.assertEqual(item_states["ChunkProcessingFailed"]["Type"], "Fail")

    def test_combiner_reads_only_chunks_in_current_manifest(self):
        s3 = FakeCombinerS3()
        with patch.dict(os.environ, {"DATA_BUCKET": "test-bucket"}), patch(
            "boto3.client", return_value=s3
        ):
            combiner = importlib.reload(importlib.import_module("lambdas.combiner"))

        result = combiner.handler({"run_id": "run-2", "total_chunks": 2}, None)

        self.assertEqual(result["files_merged"], 2)
        self.assertEqual(
            s3.read_keys,
            [
                "chunks/run-2/part-00000.jsonl",
                "chunks/run-2/part-00001.jsonl",
            ],
        )

    def test_terraform_defines_checkpoint_table_and_correct_role_trusts(self):
        cfg = {
            "names": {
                "checkpoint_table": "test-checkpoints",
                "dlq_queue": "test-dlq",
                "eb_role": "test-events-role",
                "eventbridge_rule": "test-trigger",
                "lambda_role": "test-lambda-role",
                "lambdas": {
                    "combiner": "test-combiner",
                    "generator": "test-generator",
                    "processor": "test-processor",
                    "splitter": "test-splitter",
                },
                "log_group": "/test/logs",
                "s3_bucket_prefix": "test-data-",
                "sfn_role": "test-sfn-role",
                "state_machine": "test-pipeline",
            },
            "prefix": "test-dev",
            "project_name": "test",
            "environment": "dev",
            "aws_region": "us-east-1",
            "schedule_expression": "rate(1 hour)",
            "max_concurrency": 10,
            "default_mock_size_mb": 10,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            build_dir = Path(temp_dir)
            generate_terraform_json(cfg, build_dir)
            generated = json.loads((build_dir / "main.tf.json").read_text())

        resources = generated["resource"]
        table = resources["aws_dynamodb_table"]["chunk_checkpoints"]
        self.assertEqual(table["name"], "test-checkpoints")
        self.assertEqual(table["hash_key"], "run_id")
        self.assertEqual(table["range_key"], "chunk_id")
        processor_env = resources["aws_lambda_function"]["processor"]["environment"]["variables"]
        self.assertEqual(processor_env["CHECKPOINT_TABLE"], "test-checkpoints")

        roles = resources["aws_iam_role"]
        self.assertEqual(
            json.loads(roles["lambda_role"]["assume_role_policy"])["Statement"][0]["Principal"]["Service"],
            "lambda.amazonaws.com",
        )
        self.assertEqual(
            json.loads(roles["sfn_role"]["assume_role_policy"])["Statement"][0]["Principal"]["Service"],
            "states.amazonaws.com",
        )
        self.assertEqual(
            json.loads(roles["eb_sfn_role"]["assume_role_policy"])["Statement"][0]["Principal"]["Service"],
            "events.amazonaws.com",
        )


if __name__ == "__main__":
    unittest.main()
