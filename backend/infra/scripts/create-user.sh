#!/usr/bin/env bash
# Create a FoodPath user in the deployed Cognito pool (self-sign-up is off: accounts exist only when created here).
#   scripts/create-user.sh person@example.com            # ordinary user
#   scripts/create-user.sh you@example.com --admin       # administrator (/api/admin/*)
# Prompts for a password and prints a 1-hour access token. Uses the stack outputs in cdk.outputs.json if present,
# otherwise reads them from CloudFormation (AWS_PROFILE / AWS_REGION as usual).
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_DEFAULT_OUTPUT=json        # a profile with "output = None" (or any odd value) would break every aws call below
EMAIL=${1:?usage: create-user.sh email [--admin]}
ADMIN=${2:-}
PY=../../.venv312/bin/python
read -r POOL CLIENT REGION < <($PY - <<'PY'
import json, os, boto3
try:
    o = json.load(open("cdk.outputs.json")); auth = next(v for k, v in o.items() if k.endswith("-Auth"))
except (OSError, StopIteration):
    cf = boto3.client("cloudformation", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    auth = {x["OutputKey"]: x["OutputValue"] for x in cf.describe_stacks(StackName="FoodPath-Auth")["Stacks"][0]["Outputs"]}
print(auth["UserPoolId"], auth["UserPoolClientId"], auth["UserPoolId"].split("_")[0])
PY
)
read -r -s -p "Password for $EMAIL (min 10 chars, upper+lower+digit): " PW; echo
if ! aws cognito-idp admin-get-user --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" >/dev/null 2>&1; then
  aws cognito-idp admin-create-user --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --message-action SUPPRESS \
    --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true >/dev/null
fi
aws cognito-idp admin-set-user-password --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --password "$PW" --permanent
if [ "$ADMIN" = "--admin" ]; then
  aws cognito-idp admin-add-user-to-group --region "$REGION" --user-pool-id "$POOL" --username "$EMAIL" --group-name admin
fi
TOKEN=$(aws cognito-idp initiate-auth --region "$REGION" --client-id "$CLIENT" --auth-flow USER_PASSWORD_AUTH \
  --auth-parameters USERNAME="$EMAIL",PASSWORD="$PW" --query AuthenticationResult.AccessToken --output text)
echo "User $EMAIL ready${ADMIN:+ (admin)}. Access token (valid 1 hour):"
echo "$TOKEN"
