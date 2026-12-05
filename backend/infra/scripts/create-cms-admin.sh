#!/usr/bin/env bash
# Create (or reset the password of) an administrator of the pantry inventory CMS. CMS accounts live in their own
# Cognito pool, separate from FoodPath's: this account cannot sign in to FoodPath, and a FoodPath account (even an
# admin) cannot sign in to the CMS. Everyone else gets a CMS account only by registering from an invite link.
#   AWS_PROFILE=... scripts/create-cms-admin.sh you@example.com
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_DEFAULT_OUTPUT=json        # a profile with "output = None" (or any odd value) would break every aws call below
EMAIL=$(echo "${1:?usage: create-cms-admin.sh you@example.com}" | tr '[:upper:]' '[:lower:]')
PY=../../.venv312/bin/python
read -r POOL REGION < <($PY - <<'PY'
import json, os, boto3
try:
    o = json.load(open("cdk.outputs.json")); auth = next(v for k, v in o.items() if k.endswith("-Auth"))
    pool = auth["CmsUserPoolId"]
except (OSError, StopIteration, KeyError):
    cf = boto3.client("cloudformation", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    pool = next(x["OutputValue"] for x in cf.describe_stacks(StackName="FoodPath-Auth")["Stacks"][0]["Outputs"] if x["OutputKey"] == "CmsUserPoolId")
print(pool, pool.split("_")[0])
PY
)
read -r -s -p "CMS password for $EMAIL (min 10 chars, upper+lower+digit): " PW; echo
if ! aws cognito-idp admin-get-user --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" >/dev/null 2>&1; then
  aws cognito-idp admin-create-user --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --message-action SUPPRESS \
    --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true >/dev/null
fi
aws cognito-idp admin-set-user-password --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --password "$PW" --permanent
aws cognito-idp admin-add-user-to-group --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --group-name admin
echo "CMS administrator $EMAIL ready. Sign in at the CmsUrl output (…/cms/)."
