# Progress

Read this first when starting a new session. The specification is [SPEC.md](SPEC.md).

## Status on 2026-12-12

| Days | Work | State |
|---|---|---|
| 1-11 | Services, gateway, SQS, resilience, tests, Terraform, CI/CD, AI | Done |
| 12 | Monitoring | Code and AWS resources exist. Production deploy of it failed on `main`; fixes are in this change. Alarm email and dashboards not verified |
| 13 | Chaos | Seven local experiments pass. Bad-deploy drill on the server not done |
| 14 | Load test | Done locally. EC2 test not done |
| 15 | Frontend and hardening | Done. HTTPS and branch protection not done |
| 16 | Docs and numbers | Done, except recording the video |

## Decisions

- The web UI is plain HTML, CSS and ES modules inside the gateway image (no build step).
- The gateway image is built from the repository root.
- Product writes require `INTERNAL_API_KEY`.
- Database pool per service: 10 + 30 overflow, matching FastAPI's 40 threads.
- The deploy job skips with a warning when the EC2 instance is not running.

## AWS identifiers (not secrets)

Region `ap-south-1`. Other values: `terraform output` in `infra/terraform`.

## Open items (need the AWS account owner)

1. Start the instance, re-run the deploy job, check the site and the `ShopSphere` metrics.
2. `alert_email` in `terraform.tfvars` is a placeholder: set a real one, apply, confirm the SNS email.
3. After deploy: bad-deploy drill, alarm time-to-detect, load test on EC2.
4. HTTPS before opening port 80 to the internet. See [security.md](security.md).
5. Branch protection on `main`.
