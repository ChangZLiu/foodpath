#!/usr/bin/env python3
"""FoodPath v1 (launch tier, design section 4.1) as four stacks:

    FoodPath-Waf    us-east-1   WAF web ACL for CloudFront (managed rules + /api/turn rate limit)   [optional]
    FoodPath-Auth   region      Cognito user pool (email sign-in), app client, "admin" group
    FoodPath-Data   region      DynamoDB (sessions, counters), Aurora PostgreSQL Serverless v2 (users, plans, history),
                                KMS key for health/location fields, sites bucket + converter Lambda
    FoodPath-Api    region      API Lambda (container image, streaming function URL) + CloudFront + static bucket

Settings come from cdk.json "context" and can be overridden with -c key=value (see README)."""
from __future__ import annotations

import os

import aws_cdk as cdk

from stacks.api import ApiStack
from stacks.auth import AuthStack
from stacks.data import DataStack
from stacks.waf import WafStack

app = cdk.App()


def ctx(key: str, default=None):
    v = app.node.try_get_context(key)
    return default if v is None or v == "" else v


def flag(key: str, default: bool) -> bool:
    v = ctx(key, default)
    return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")


account = ctx("account", os.environ.get("CDK_DEFAULT_ACCOUNT"))
region = ctx("region", os.environ.get("CDK_DEFAULT_REGION", "us-east-1"))
prefix = ctx("prefix", "FoodPath")
env = cdk.Environment(account=account, region=region)
# the database VPC uses zones <region>a and <region>b; answering CDK's zone lookup here lets synth run without credentials
for r in {region, "us-east-1"}:
    key = f"availability-zones:account={account}:region={r}"
    if account and app.node.try_get_context(key) is None:
        app.node.set_context(key, [f"{r}a", f"{r}b", f"{r}c"])
destroy = flag("destroyDataOnDelete", False)

waf = None
if flag("waf", True):
    waf = WafStack(app, f"{prefix}-Waf", env=cdk.Environment(account=account, region="us-east-1"), cross_region_references=True,
                   turn_rate_per_5min=int(ctx("wafTurnRatePer5Min", 300)))
auth = AuthStack(app, f"{prefix}-Auth", env=env, destroy=destroy, self_sign_up=flag("selfSignUp", False))
data = DataStack(app, f"{prefix}-Data", env=env, destroy=destroy, seed_demo_sites=flag("seedDemoSites", True),
                 user_store=ctx("userStore", "postgres"), aurora_max_acu=float(ctx("auroraMaxAcu", 2)),
                 aurora_auto_pause_minutes=int(ctx("auroraAutoPauseMinutes", 120)),
                 photo_retention_days=int(ctx("cmsPhotoRetentionDays", 30)))
api = ApiStack(app, f"{prefix}-Api", env=env, cross_region_references=waf is not None, auth=auth, data=data,
               web_acl_arn=waf.web_acl_arn if waf else None,
               llm_backend=ctx("llmBackend", "openrouter"), selfhosted_base_url=ctx("selfHostedBaseUrl"),
               llm_fallback=ctx("llmFallback"), fallback_model_id=ctx("fallbackModelId", "qwen/qwen3-32b"),
               travel=ctx("travel"), otp_url=ctx("otpUrl"),
               model_id=ctx("modelId", "qwen/qwen3-32b" if ctx("llmBackend", "openrouter") == "openrouter" else "qwen.qwen3-32b-v1:0"),
               price_in_per_m=float(ctx("priceInPerM", 0.08)), price_out_per_m=float(ctx("priceOutPerM", 0.28)),
               daily_cap=int(ctx("dailyCap", 500)),
               spend_economy_usd=float(ctx("spendEconomyUsdDay", 1.0)), spend_pause_usd=float(ctx("spendPauseUsdDay", 1.6)),
               reserved_concurrency=int(ctx("reservedConcurrency", 0)), alert_email=ctx("alertEmail"),
               monthly_budget_usd=float(ctx("monthlyBudgetUsd", 75)), frontend_dir=ctx("frontendDir"),
               require_sign_in=flag("requireSignIn", True), nutrition_qa=flag("nutritionQa", False),
               cms=flag("cms", True), cms_model_id=ctx("cmsModelId", "anthropic.claude-opus-5-5"),
               cms_fallback_model_id=ctx("cmsFallbackModelId", "anthropic.claude-opus-4-8"), cms_frontend_dir=ctx("cmsFrontendDir"),
               vision=ctx("vision"), vision_model_id=ctx("visionModelId", "anthropic/claude-haiku-5.5"))

for stack in (s for s in (waf, auth, data, api) if s):
    cdk.Tags.of(stack).add("project", "foodpath")
app.synth()
