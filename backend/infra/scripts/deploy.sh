#!/usr/bin/env bash
# Deploy FoodPath to the AWS account of the current credentials.
#   scripts/deploy.sh [extra cdk args, e.g. -c alertEmail=me@example.com -c waf=false]
# CDK_APPROVAL=never skips the IAM/security-group review prompt (non-interactive runs); SKIP_FRONTEND_BUILD=1 skips the app build
set -euo pipefail
cd "$(dirname "$0")/.."

NODE_BIN=$(ls -d "$HOME"/.nvm/versions/node/v2[2-9]*/bin 2>/dev/null | tail -1 || true)
[ -n "$NODE_BIN" ] && export PATH="$NODE_BIN:$PATH"
node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 22 ? 1 : 0)' || { echo "Node >= 22 required (nvm install 22)"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running: start Docker Desktop (the API image is built locally)"; exit 1; }
[ -x ../../.venv312/bin/python ] || { echo "Python env missing: see README (../../.venv312)"; exit 1; }

ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || true)
[ -n "$ACCOUNT" ] || { echo "No valid AWS credentials: run 'aws configure' / 'aws sso login' (and set AWS_PROFILE)"; exit 1; }
REGION=$(../../.venv312/bin/python -c 'import json;print(json.load(open("cdk.json"))["context"]["region"])')
for a in "$@"; do case $a in region=*) REGION=${a#region=};; esac; done
echo "Deploying to account $ACCOUNT, region $REGION (WAF, when enabled, in us-east-1)"

npm ci --silent
# the web app published at / (cdk.json frontendDir); its Cognito settings are in frontend/.env.aws
if [ "${SKIP_FRONTEND_BUILD:-}" != "1" ]; then
  (cd ../../frontend && npm ci --silent && npm run build:aws)
  (cd ../../cms-frontend && npm ci --silent && npm run build)     # the staff CMS, published at /cms/
fi
npx cdk bootstrap $(printf 'aws://%s/%s\n' "$ACCOUNT" "$REGION" "$ACCOUNT" us-east-1 | sort -u)
npx cdk deploy --all --require-approval "${CDK_APPROVAL:-broadening}" -c account="$ACCOUNT" -c region="$REGION" --outputs-file cdk.outputs.json "$@"

# The web apps need their user pool's client id, which exists only after the Auth stack is deployed (a new region or a
# new pool gets a new one): FoodPath's in frontend/.env.aws, the CMS's own pool in cms-frontend/.env.production. Write
# them and, if either changed, rebuild and republish both apps.
if [ "${SKIP_FRONTEND_BUILD:-}" != "1" ] && ../../.venv312/bin/python - <<'PY'
import json, re, sys
o = json.load(open("cdk.outputs.json"))
auth = next(v for k, v in o.items() if k.endswith("-Auth"))
changed = False
def put(path, pool, client, key="VITE_COGNITO_CLIENT_ID"):
    global changed
    env = open(path).read()
    new = re.sub(r"(?m)^VITE_COGNITO_REGION=.*$", "VITE_COGNITO_REGION=" + pool.split("_")[0], env)
    new = re.sub(r"(?m)^" + key + r"=.*$", key + "=" + client, new)
    if new != env:
        open(path, "w").write(new)
        print(path, "updated for user pool", pool)
        changed = True
for f in ("../../frontend/.env.aws", "../../frontend/.env.ios"):      # the web app and the iOS app
    put(f, auth["UserPoolId"], auth["UserPoolClientId"])
if "CmsUserPoolId" in auth:
    for f in ("../../cms-frontend/.env.production", "../../cms-frontend/.env.ios"):
        put(f, auth["CmsUserPoolId"], auth["CmsUserPoolClientId"])
    for f in ("../../frontend/.env.aws", "../../frontend/.env.ios"):  # the app's "I run a food pantry" sign-in
        put(f, auth["CmsUserPoolId"], auth["CmsUserPoolClientId"], "VITE_CMS_COGNITO_CLIENT_ID")
sys.exit(0 if changed else 1)       # 1 = already current: nothing to republish
PY
then
  (cd ../../frontend && npm run build:aws)
  (cd ../../cms-frontend && npm run build)
  npx cdk deploy "$(../../.venv312/bin/python -c 'import json;print(json.load(open("cdk.json"))["context"]["prefix"])')-Api" \
    --require-approval "${CDK_APPROVAL:-broadening}" -c account="$ACCOUNT" -c region="$REGION" "$@"    # outputs unchanged: keep the full file
fi
echo; echo "Outputs written to infra/cdk.outputs.json. Next: scripts/create-admin.sh you@example.com (FoodPath),"
echo "scripts/create-cms-admin.sh you@example.com (pantry inventory CMS: a separate account)"
