# AWS Learning: EventBridge → Step Functions → Lambda PoC

This repository is a minimal, production-oriented starter for a DevSecOps-friendly AWS workflow using:

- Lambda for business logic
- EventBridge for scheduled invocations
- Step Functions for orchestration
- S3 for durable state and artifact storage
- Terraform for AWS infrastructure as code
- Puppet for deployment orchestration / CD hooks
- GitHub Actions for CI

The goal is to help a developer/devsecops engineer build a local-first Lambda POC and then deploy it in AWS using a cloud-agnostic approach that can scale beyond the initial proof of concept.

## 1. High-level architecture

The target architecture is:

- EventBridge Scheduler fires on a cron schedule or fixed rate.
- EventBridge invokes a Step Functions state machine.
- Step Functions orchestrates Lambda execution.
- Lambda processes the business event, updates checkpoints, and writes logs.
- S3 stores state/checkpoints and deployment artifacts.
- Terraform defines the AWS resources.
- GitHub Actions performs CI validation.
- Puppet or an external CD tool can trigger Terraform apply in an environment.

Diagram:

EventBridge Scheduler
  -> Step Functions State Machine
    -> Lambda function
       -> Writes execution checkpoints
       -> Logs result / errors
       -> Retries using idempotent logic

## 2. Why the Lambda is checkpointed and idempotent

To satisfy the requirement that a stopped or failed Lambda can resume from the last successful step without reprocessing everything, the Lambda code stores an execution checkpoint keyed by an execution identifier. When a failure occurs, the Lambda saves the last successful index and exits. On the next invocation, the code resumes from that point instead of starting from the beginning.

This local example uses a JSON file checkpoint in a local directory, which demonstrates the same pattern you would implement with DynamoDB or S3 in AWS production.

## 3. Repository layout

- apps/lambda_processor/ - source code for the Lambda function and local tests
- infrastructure/terraform/ - Terraform IaC for AWS resources
- infrastructure/puppet/manifests/ - Puppet manifest skeleton for CD orchestration
- .github/workflows/ci.yml - CI workflow for tests and Terraform validation

## 4. Development workflow

### Step 1: Build the Lambda locally

Create and activate a virtual environment:

```bash
cd /home/runner/work/aws-learning/aws-learning
python3 -m venv .venv
source .venv/bin/activate
pip install -r apps/lambda_processor/requirements.txt
```

Run the local unit tests:

```bash
pytest apps/lambda_processor/tests -q
```

The Lambda source is in `apps/lambda_processor/lambda_function.py` and the checkpointing logic is in that module.

### Step 2: Understand the Lambda flow

The important parts of the Lambda are:

- `execution_key` identifies one scheduled job execution.
- `read_checkpoint()` loads the last saved state.
- `write_checkpoint()` persists progress after each item is processed.
- `process_event()` resumes from `next_index` when the same execution key is retried.

This keeps the workflow idempotent when a Lambda stops or fails.

### Step 3: Local testing of failure recovery

The sample function can simulate a failure after a chosen item. The test ensures that:

1. a failure saves the checkpoint,
2. the next invocation resumes from the last recorded item,
3. the function finishes successfully without duplicate processing.

Example command:

```bash
python apps/lambda_processor/lambda_function.py
```

## 5. CI pipeline setup

The repository has a basic GitHub Actions CI pipeline with the following jobs:

- Checkout code
- Set up Python 3.12
- Install test dependencies
- Run unit tests
- Set up Terraform
- Run `terraform fmt -check` to validate infrastructure formatting

The workflow is in `.github/workflows/ci.yml`.

If you want to extend it later, add:

- `terraform validate`
- `terraform plan`
- security scanning with Trivy or Checkov
- container image scanning
- static code analysis

## 6. CD pipeline setup

Use Terraform as the IaC source of truth for all AWS resources. Puppet can be used as an orchestrator or deployment wrapper that triggers or stages the Terraform apply in a controlled environment.

Recommended pattern:

- Terraform provisions AWS resources for Lambda, Step Functions, EventBridge, IAM, and S3 state bucket.
- Puppet applies environment-specific policies and config files.
- GitHub Actions triggers deployment jobs after CI passes.
- A deployment pipeline runs `terraform init` and `terraform apply -auto-approve` against the target environment.

The Puppet manifest skeleton is available at:

- `infrastructure/puppet/manifests/lambda-cd.pp`

## 7. Terraform infrastructure design

The Terraform code in `infrastructure/terraform/` creates the following core AWS resources:

- S3 bucket for application state
- Lambda execution role
- Lambda function
- Step Functions state machine
- EventBridge schedule rule
- EventBridge target configuration
- IAM role + policies for Step Functions and EventBridge

Important note:

- The sample Terraform is intentionally minimal and demonstrates the architecture.
- In production you should also add:
  - S3 versioning
  - KMS encryption
  - dead-letter queue (DLQ)
  - CloudWatch alarms
  - DynamoDB or S3 checkpoint persistence for the real Lambda execution state
  - environment-specific variable injection

## 8. Recommended production hardening for this POC

To move from a POC to a production-ready DevSecOps deployment, add the following:

- Use DynamoDB for idempotency and state management instead of local files.
- Add DLQ and retries on Step Functions and Lambda.
- Use AWS X-Ray for tracing.
- Add CloudWatch alarms and dashboards.
- Use AWS Secrets Manager or SSM Parameter Store for secrets.
- Run `terraform validate` and `terraform plan` in CI before deployment.
- Use policy-as-code and security scanning in the pipeline.
- Split code repos: application code in one repo, IaC/devsecops in another repo.

## 9. Step-by-step implementation plan

### Step A: Create the application code repo

Keep the application service code separate from the infrastructure code. In this repo, the application lives in `apps/lambda_processor/`.

Recommended split:

- Repo 1: application code (business logic, unit tests)
- Repo 2: infrastructure/DevSecOps code (Terraform, Puppet, CI/CD)

### Step B: Build and test locally

- Write business logic
- Add test cases
- Run unit tests
- Confirm checkpoints resume correctly

### Step C: Add CI

- Use GitHub Actions
- Run linting, tests, and Terraform checks
- Prevent bad code from reaching the deploy branch

### Step D: Add IaC for AWS resources

- Write Terraform definitions
- Add IAM least-privilege policies
- Add scheduled EventBridge rule
- Add Step Functions task for Lambda execution

### Step E: Configure CD

- Use Puppet manifest or a CD tool to trigger infrastructure deployment
- Run `terraform init` and `terraform apply`
- Promote through dev, test, and prod

### Step F: Add observability and security

- CloudWatch logs
- Step Function execution history
- failed execution alerts
- security scanning

## 10. Example EventBridge schedule

A typical EventBridge cron expression for daily execution looks like:

```json
"cron(0 7 * * ? *)"
```

This means:

- every day at 07:00 UTC
- trigger EventBridge
- Step Functions receives the event
- Lambda processes the event
- the workflow checkpoints progress and resumes on failures

## 11. Production-ready next improvements

The following are the next enhancements to move this POC into a more realistic production baseline:

1. Replace local file checkpointing with DynamoDB or S3 state tracking.
2. Add AWS Lambda layers for shared dependencies.
3. Package the Lambda zip artifact in CI before Terraform deploys it.
4. Add Step Functions `Catch` and `Retry` logic.
5. Add event payload validation.
6. Add end-to-end integration tests that call Step Functions locally or via SAM.
7. Add a separate GitHub Actions deployment workflow that only runs on main after CI passes.

## 12. Final guidance

For your specific use case, the best path is:

1. Build the Lambda app locally and test idempotent retries.
2. Add CI in GitHub Actions.
3. Define AWS resources using Terraform.
4. Use an EventBridge schedule to launch a Step Functions workflow.
5. Create a clean separation between app repository and DevSecOps repository.
6. Add Puppet or your CD engine to orchestrate deployment.
7. Harden the setup with observability, retries, and least-privilege IAM.

This repo is the starting point for that workflow. You can continue by adding actual Lambda code, a packaged artifact zip, and richer Step Functions definitions as you move toward production.
