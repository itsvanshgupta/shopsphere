# Security notes

## Threat model

| Asset | Threat | Mitigation | Remaining risk |
|---|---|---|---|
| Passwords | Database leak | bcrypt hashes only, 8 characters minimum, never returned by the API | No complexity or breached-password check |
| Accounts | Password guessing | Gateway limits `login` and `register` to 1 request/s per IP (burst 10) | Attackers with many IPs; no account lockout |
| Login tokens | Theft | 60 minute JWT; UI keeps it in `sessionStorage`; strict Content-Security-Policy; UI never uses `innerHTML` | **HTTP only**: tokens can be read on the network until HTTPS is added |
| Prices and stock | Public tampering | Product writes need `X-Internal-Key`; gateway allows only `GET` on `/api/products` and strips that header from outside requests | One shared key for all internal calls |
| Internal user data | Direct access | `/internal/*` is not routed; needs the key | - |
| Orders | Reading other users' orders | Ownership check (`403`) | Imported Olist orders (no owner) are readable by any signed-in user, by design |
| Payments | Double charge from duplicate messages | Unique `order_id`, idempotent consumers | Payment is simulated |
| AI assistant | Prompt injection through reviews | Reviews are delimited as data, strict JSON parsing, citations checked against retrieved IDs | LLM output can still be wrong |
| AI quota | Cost or quota exhaustion | Per-user limit, gateway limit, daily budget | - |
| Cloud credentials | Leaked keys | GitHub uses OIDC (no stored keys); EC2 uses an IAM role; secrets live in SSM and a git-ignored `.env`; gitleaks scans history in CI | The local development SQS key is long-lived |
| Supply chain | Malicious or vulnerable dependency | Actions pinned to commit SHAs, scanner images pinned by digest, Trivy fails on fixable CRITICAL findings, Dependabot | Python packages use version ranges, not a lock file |
| Server | Remote access | SSH only from the owner's IP, IMDSv2 required, encrypted disk, deploys over SSM | - |

## Gateway headers

`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer`, `Permissions-Policy`. The Nginx version is hidden.

## Still to do before opening port 80 to everyone

These need the AWS account owner:

1. Add HTTPS (a domain with Caddy or Let's Encrypt, or CloudFront in front of the server).
2. Only then set `http_allowed_cidr = "0.0.0.0/0"` in `terraform.tfvars` and apply.
3. Replace the `@example.com` `alert_email` in `terraform.tfvars`, apply, and confirm the SNS email.
4. Delete or rotate any admin access key that is no longer needed.
5. Turn on branch protection for `main` (require a pull request and green checks).
6. Review each IAM policy in `infra/terraform` for least privilege.
