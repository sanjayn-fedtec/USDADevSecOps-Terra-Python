# AWS Cost Estimate

**Region:** `us-east-1`  
**Environment:** Development  
**Currency:** USD, before taxes

| Usage scenario | Estimated monthly cost | Suggested budget |
|---|---:|---:|
| Idle deployment, negligible logs/storage | < $1 | $5 |
| 100 MB pipeline, once daily | $1-$3 | $10 |
| 500 MB pipeline, once daily | $2-$5 | $15 |
| 8 GB pipeline, once daily | $5-$12 | $20 |
| 8 GB pipeline, hourly | $60-$100 | $125 |

## Assumptions

- Lambda executions and first-time data generation use the configuration in `src/config.json`.
- Standard S3 storage is used.
- Data is retained for approximately three days for input and chunk objects.
- CloudWatch Logs contains normal error-level Step Functions logging and small Lambda logs.
- No VPC, NAT gateway, X-Ray, Secrets Manager, encryption key, or third-party monitoring is included.
- No transfer between AWS regions or public internet transfer is included.
- AWS support plan and taxes are excluded.

## 100 MB Daily Estimate

Approximately 30 executions per month:

| Service | Estimated cost |
|---|---:|
| Lambda | $0.10 or less; mostly covered by free tier |
| Step Functions | $0.10-$0.50 |
| S3 storage and requests | $0.50-$1.00 |
| DynamoDB on-demand | $0.05 or less |
| SQS/DLQ | < $0.10 |
| CloudWatch Logs | $0.10-$1.00 |
| **Estimated total** | **$1-$3/month** |

Approximately four processor Lambda invocations run per 100 MB execution, based on the 32 MB chunk size.

## Single On-Demand Run

The estimated cost varies with the generated input size and Lambda execution duration:

| Input size | Processor chunks | Estimated cost per run |
|---|---:|---:|
| 10 MB | 1 | < $0.01 |
| 100 MB (default) | 4 | $0.01-$0.03 |
| 500 MB | 16 | $0.02-$0.10 |
| 8 GB | 256 | $0.20-$1.00 |

For a typical 100 MB run, most AWS charges are from Step Functions transitions, Lambda duration, and S3 requests. Temporary S3 storage left for three days normally adds less than $0.001 to the run cost.

These ranges include only AWS usage charges. Local Terraform, Python, and test execution have no AWS cost. Retries, failures, repeated resume attempts, or unusually slow processor executions can increase a run's cost.

## 8 GB Daily Estimate

Approximately 256 processor invocations per execution:

| Service | Estimated cost |
|---|---:|
| Lambda | $0.50-$1.50/month |
| Step Functions | $1.00-$3.00/month |
| S3 storage and requests | $2.00-$5.00/month |
| DynamoDB | $0.50-$1.50/month |
| CloudWatch Logs | $0.50-$2.00/month |
| **Estimated total** | **$5-$12/month** |

The cost could be higher if Lambda duration approaches its configured timeout or the pipeline is retried and reprocesses data.

## Idle/Low-Volume Resources

The following generally have little or no idle cost:

- IAM roles and policies
- EventBridge schedule
- Step Functions state machine
- DynamoDB table
- SQS queue
- Lambda functions
- Terraform infrastructure

A CloudWatch Lambda log group with default unlimited retention can become the largest unexpected cost over time.

## Cost-Control Recommendations

- Keep the 100 MB default for development.
- Retain CloudWatch Logs for 14 days or less.
- Add Lambda, Step Functions, S3, and DynamoDB CloudWatch cost alarms.
- Set AWS Budgets at **$10 development / $25 test / $125 production**.
- Export and verify AWS CUR or billing-cost data after the first month.
- Use CloudWatch cost anomaly detection.
- Add S3 lifecycle expiration for combined output if final files are not needed beyond three days.

Running `src/deploy.py` itself has no AWS infrastructure cost beyond the resources it creates.
