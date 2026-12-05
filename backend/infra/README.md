# FoodPath infrastructure (AWS CDK, Python)

Deploys the v1 launch tier of `../../backend-design.md` (section 4.1) to one AWS account:

| Stack | Region | Contents |
|---|---|---|
| `FoodPath-Waf` | us-east-1 | WAF web ACL for CloudFront: IP reputation, common rules, known bad inputs, `/api/turn` rate limit per IP |
| `FoodPath-Auth` | your region | Cognito user pool (email sign-in), app client, `admin` group |
| `FoodPath-Data` | your region | DynamoDB table (conversation state, usage counters), **Aurora PostgreSQL Serverless v2** (users, profiles, plans, history; scales to 0, Data API, migrations run after each deploy), KMS key, sites bucket, converter Lambda, demo sites |
| `FoodPath-Api` | your region | API Lambda (the backend container image, streaming function URL), CloudFront, web bucket, error alarm, budget |

## Before the first deploy

1. **AWS credentials** for your account. The ones stored in `~/.aws` were rejected (`InvalidClientTokenId`) when I
   checked. Refresh them with `aws configure` (access key) or `aws configure sso` then `aws sso login`, and
   `export AWS_PROFILE=...` if you use a named profile. Your AWS CLI (2.1.31) is old: it works for these scripts,
   but upgrade it if you want `aws bedrock ...` commands.
2. **Model access**: with the default `llmBackend=openrouter`, an OpenRouter key with credits (see below). With
   `bedrock`, *Qwen3 32B* (`qwen.qwen3-32b-v1:0`) must be invocable in your region (try it in the playground).
3. **Docker Desktop running**: CDK builds the API image locally (`linux/amd64`).
4. **Node ≥ 22** (installed under nvm: `nvm use 22`) and the Python env `../../.venv312` with `pip install -r requirements.txt`.

## Deploy

```bash
cd backend/infra
scripts/deploy.sh -c alertEmail=you@example.com          # bootstraps both regions once, then deploys all stacks
scripts/create-admin.sh you@example.com                  # creates your admin user, prints an access token
scripts/create-user.sh person@example.com                # creates an ordinary user (registration is admin-only for now)
```

`deploy.sh` checks the prerequisites, runs `cdk bootstrap` for your region and us-east-1, and deploys with
`--require-approval broadening`, so it stops and shows any IAM or security-group change before applying it. The first
deploy takes 10–15 minutes, mostly CloudFront. Outputs go to `cdk.outputs.json` (`FoodPath-Api.Url` is the site).

Check it:

```bash
URL=$(jq -r '."FoodPath-Api".Url' cdk.outputs.json)
curl -s $URL/api/health
curl -N -X POST $URL/api/turn -H 'content-type: application/json' -d '{"text":"I need food in Maple County"}'
curl -s $URL/api/admin/overview -H "Authorization: Bearer $TOKEN"     # token from create-admin.sh
```

For Postman, import `../postman/FoodPath.local.postman_collection.json`, set `baseUrl` to the CloudFront URL and
`token` to the access token (deployed, `/api/auth/login` returns 404: sign-in is Cognito).

## OpenRouter API key (once per deployment)

The deploy creates the secret `FoodPath-Api` → output `OpenRouterKeySecretArn` with a placeholder. Put your key in
it from a file, so it never appears in shell history or in this repo:

```bash
mkdir -p ~/.config/foodpath && (umask 077; pbpaste > ~/.config/foodpath/openrouter.key)   # copy the key first
aws secretsmanager put-secret-value --secret-id "<OpenRouterKeySecretArn>" \
  --secret-string "$(cat ~/.config/foodpath/openrouter.key)"
aws lambda update-function-configuration --function-name "<FunctionName>" --description "key rotated $(date +%F)"  # restarts instances
```

The API reads the key at cold start; the last command forces new instances so a changed key takes effect at once.
Requests go to providers that do not store or train on data (`data_collection: deny`); `OPENROUTER_ZDR=1` restricts
them to zero-data-retention endpoints. Conversation text (which can include health details) leaves AWS to OpenRouter
and the serving provider, unlike with Bedrock.

## Settings (`cdk.json` context, override with `-c key=value`)

| Key | Default | Meaning |
|---|---|---|
| `region` | `us-east-1` | where everything goes (the WAF stack, when enabled, is always in us-east-1 for CloudFront) |
| `llmBackend` | `fake` | `fake` (deterministic sample answers, no model calls, for testing), `openrouter` (key in Secrets Manager, see below) or `bedrock` (IAM allows only `modelId`) |
| `modelId` | `qwen/qwen3-32b` (OpenRouter), `qwen.qwen3-32b-v1:0` (Bedrock) | model for every role |
| `priceInPerM` / `priceOutPerM` | 0.08 / 0.28 | $ per million tokens, used by the spend breaker; OpenRouter prices vary by provider, check the model page |
| `waf` | `false` | `false` skips the WAF stack (saves ≈ $9/month; keeps the app's own limits) |
| `dailyCap` / `spendEconomyUsdDay` / `spendPauseUsdDay` | 500 / 1.0 / 1.6 | turn cap and spend breaker (design D14) |
| `reservedConcurrency` | `0` (none) | Lambda reserved concurrency; new accounts often have a total limit of 10, so leave 0 unless raised |
| `alertEmail`, `monthlyBudgetUsd` | –, 75 | AWS Budget e-mails at 80% actual and 100% forecast |
| `seedDemoSites` | `true` | uploads the fictional demo sites; set `false` after you upload real data or each deploy resets `sites/current` |
| `nutritionQa` | `true` here (code default `false`) | nutrition answers (`NUTRITION_RECS_ENABLED`); turned on 2026-11-09 by the project owner ahead of clinical sign-off of `qa_rules.json` |
| `requireSignIn` | `true` | registered users only: every endpoint except `/api/health` needs a Cognito token (`false` allows guests) |
| `selfSignUp` | `true` | `false`: accounts exist only when an admin creates them (`scripts/create-user.sh`); `true`: anyone can register |
| `userStore` | `dynamodb` | `postgres` = Aurora for users/plans/history; `dynamodb` = everything in the one table (no database, ≈ $0 idle) |
| `auroraMaxAcu` | `2` | Aurora capacity ceiling (1 ACU ≈ 2 GB RAM); the floor is 0 |
| `auroraAutoPauseMinutes` | `120` | idle time before Aurora pauses; the first request after a pause waits ≈ 15 s while it resumes |
| `destroyDataOnDelete` | `false` | `true` lets `cdk destroy` delete the table, key, bucket and user pool (otherwise they are retained) |
| `frontendDir` | – | a built web app directory to publish at `/` (a placeholder page otherwise) |

Real site data: upload a CSV in the format of `../data/demo_sites.csv` to `s3://<SitesBucket>/raw/`. The converter
writes `sites/v<timestamp>.json.gz` and moves `sites/current` only if validation passes; running API instances pick
it up within 5 minutes.

## Cost (idle personal account, ≈ per month)

WAF ≈ $9 · KMS key $1 · Secrets Manager $0.80 (origin header + database credentials) · CloudWatch/ECR/S3 ≈ $1 ·
Lambda, DynamoDB, CloudFront, Cognito (Essentials, ≤ 10k MAU) ≈ $0 at low use · **Aurora**: storage ≈ $0.10/GB-month
while paused, ≈ $0.06/hour at 0.5 ACU while awake (each burst of use keeps it awake `auroraAutoPauseMinutes`; e.g.
one use a day ≈ $4/month; never pausing ≈ $44/month), plus 7 days of backups · **Bedrock per turn ≈ $0.003**, capped
by `dailyCap` and the spend breaker. Without WAF and with `userStore=dynamodb`: ≈ $3/month plus usage. Prices are
approximate: check them in the AWS Pricing Calculator for your region.

## Teardown

`npx cdk destroy --all`. The table, KMS key, sites bucket and user pool are **retained**, and the Aurora cluster is
deletion-protected and leaves a final **snapshot**, unless you deployed with `-c destroyDataOnDelete=true`; delete
them in the console afterwards if you really want the data gone (snapshots keep costing storage). The KMS key then
waits 30 days before deletion.

## Database schema

`../foodpath/adapters/pg_migrations/*.sql`, applied in order once each (recorded in `schema_migrations`) by a
Lambda that CDK runs after every deploy. To add a change, add `0002_<name>.sql`; never edit an applied file.
Against a local Postgres: `DATABASE_URL=postgresql://... python -m foodpath.adapters.pg_migrate`.

## Differences from the design doc

- **Origin lock**: a secret header (`X-Origin-Verify`, generated in Secrets Manager) instead of origin access
  control on the function URL. With OAC every POST client must send a SHA-256 of the body, which browsers and
  Postman don't do.
- **Sign-in by e-mail**, not phone/SMS (D10): SMS needs SNS sandbox exit and US sender registration first.
- **x86_64** Lambda instead of ARM: the image is built on this Intel Mac without emulation.
- **Users, plans and history on Aurora Serverless v2 in v1** (the design had DynamoDB in v1, Postgres in v2),
  reached through the Data API so the Lambda stays out of the VPC and no NAT gateway or endpoints are needed.
- No WAF on the Cognito user pool yet, and the WAF rate rule is IP-only (the design also keys by session cookie).
