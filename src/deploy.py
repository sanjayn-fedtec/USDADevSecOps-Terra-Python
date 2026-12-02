import argparse
import json
import os
import subprocess
import zipfile
from pathlib import Path
from tf_builder import generate_terraform_json

LAMBDAS_DIR = Path("lambdas")


def load_config(config_path: str, project: str = None, env: str = None) -> dict:
    cfg = json.loads(Path(config_path).read_text()) if Path(config_path).exists() else {}
    proj = project or cfg.get("project_name", "chunk-pipeline")
    environ = env or cfg.get("environment", "dev")
    prefix = f"{proj}-{environ}"
    names = cfg.get("names", {})
    lnames = names.get("lambdas", {})

    # Use custom iam_role_prefix if provided, otherwise default to "{project}-{env}-"
    role_prefix = names.get("iam_role_prefix", f"{prefix}-")

    return {
        "project_name": proj,
        "environment": environ,
        "prefix": prefix,
        "aws_region": cfg.get("aws_region", "us-east-1"),
        "schedule_expression": cfg.get("schedule_expression", "rate(1 hour)"),
        "max_concurrency": cfg.get("max_concurrency", 150),
        "default_mock_size_mb": cfg.get("default_mock_size_mb", 100),
        "names": {
            "s3_bucket_prefix": names.get("s3_bucket_prefix", f"{prefix}-storage-"),
            "state_machine": names.get("state_machine", f"{prefix}-state-machine"),
            "eventbridge_rule": names.get("eventbridge_rule", f"{prefix}-trigger"),
            "dlq_queue": names.get("dlq_queue", f"{prefix}-failed-dlq"),
            "log_group": names.get("log_group", f"/aws/vendedlogs/states/{prefix}-logs"),
            "checkpoint_table": names.get("checkpoint_table", f"{prefix}-chunk-checkpoints"),
            "lambda_role": names.get("lambda_role", f"{role_prefix}lambda-role"),
            "sfn_role": names.get("sfn_role", f"{role_prefix}sfn-role"),
            "eb_role": names.get("eb_role", f"{role_prefix}eb-role"),
            "lambdas": {k: lnames.get(k, f"{prefix}-{k}") for k in ("generator", "splitter", "processor", "combiner")},
        },
    }



def package_lambdas(build_dir: Path) -> None:
    build_dir.mkdir(parents=True, exist_ok=True)
    for name in ("generator.py", "splitter.py", "processor.py", "combiner.py"):
        src = LAMBDAS_DIR / name
        if not src.exists():
            raise FileNotFoundError(f"Missing Lambda file: {src}")
        with zipfile.ZipFile(build_dir / f"{src.stem}.zip", "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(src, arcname=src.name)


def run_terraform(build_dir: Path, action: str) -> None:
    subprocess.run(["terraform", "init"], cwd=build_dir, env=os.environ.copy(), check=True)
    cmd = ["terraform", action] + (["-auto-approve"] if action in ("apply", "destroy") else [])
    subprocess.run(cmd, cwd=build_dir, env=os.environ.copy(), check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="config.json")
    p.add_argument("--project")
    p.add_argument("--env")
    p.add_argument("--action", default="plan", choices=["plan", "apply", "destroy"]) # default to plan for development
    args = p.parse_args()

    config = load_config(args.config, args.project, args.env)
    out_dir = Path("build") / config["prefix"]
    package_lambdas(out_dir)
    generate_terraform_json(config, out_dir)
    run_terraform(out_dir, args.action)
