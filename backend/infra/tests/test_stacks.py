"""Synthesizes the stacks (no AWS account, no Docker) and checks the properties the design depends on."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

INFRA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INFRA))

from stacks.api import ApiStack  # noqa: E402
from stacks.auth import AuthStack  # noqa: E402
from stacks.data import DataStack  # noqa: E402
from stacks.waf import WafStack  # noqa: E402

ENV = cdk.Environment(account="111111111111", region="us-east-2")


AZ = {f"availability-zones:account=111111111111:region={r}": [f"{r}a", f"{r}b", f"{r}c"] for r in ("us-east-1", "us-east-2")}


def build(user_store: str, llm_backend: str = "openrouter"):
    app = cdk.App(context={"@aws-cdk/core:defaultCrossStackReferences": "strong", **AZ})
    waf = WafStack(app, "W", env=cdk.Environment(account="111111111111", region="us-east-1"), cross_region_references=True,
                   turn_rate_per_5min=300)
    auth = AuthStack(app, "A", env=ENV, destroy=False)
    data = DataStack(app, "D", env=ENV, destroy=False, seed_demo_sites=True, user_store=user_store)
    api = ApiStack(app, "P", env=ENV, cross_region_references=True, auth=auth, data=data, web_acl_arn=waf.web_acl_arn,
                   llm_backend=llm_backend, model_id="qwen/qwen3-32b" if llm_backend == "openrouter" else "qwen.qwen3-32b-v1:0", daily_cap=500, spend_economy_usd=1.0, spend_pause_usd=1.6, reserved_concurrency=0,
                   alert_email="me@example.com", monthly_budget_usd=75, frontend_dir=None,
                   selfhosted_base_url="https://llm.example.org/v1" if llm_backend == "selfhosted" else None)
    return {k: Template.from_stack(s) for k, s in {"waf": waf, "auth": auth, "data": data, "api": api}.items()}


@pytest.fixture(scope="module")
def templates():
    return build("postgres")


def test_table_is_on_demand_with_pitr_ttl_and_retained(templates):
    t = templates["data"]
    t.has_resource("AWS::DynamoDB::Table", {"DeletionPolicy": "Retain", "Properties": Match.object_like({
        "BillingMode": "PAY_PER_REQUEST", "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
        "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True}, "DeletionProtectionEnabled": True})})
    t.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})


def test_api_streams_and_is_locked_to_cloudfront(templates):
    t = templates["api"]
    t.has_resource_properties("AWS::Lambda::Url", {"AuthType": "NONE", "InvokeMode": "RESPONSE_STREAM"})
    t.has_resource_properties("AWS::Lambda::Function", {"PackageType": "Image", "Environment": {"Variables": Match.object_like({
        "LLM_BACKEND": "openrouter", "AUTH": "cognito", "SESSION_STORE": "dynamodb", "CRYPTO": "kms",
        "ORIGIN_VERIFY_SECRET": Match.any_value()})}})
    t.has_resource_properties("AWS::CloudFront::Distribution", {"DistributionConfig": Match.object_like({
        "Origins": Match.array_with([Match.object_like({"OriginCustomHeaders": [Match.object_like({"HeaderName": "X-Origin-Verify"})]})]),
        "CacheBehaviors": [Match.object_like({"PathPattern": "/api/*", "ViewerProtocolPolicy": "https-only"})]})})


def test_openrouter_key_comes_from_secrets_manager_not_env(templates):
    t = templates["api"]
    t.has_resource_properties("AWS::Lambda::Function", {"PackageType": "Image", "Environment": {"Variables": Match.object_like({
        "LLM_BACKEND": "openrouter", "MODEL_ID": "qwen/qwen3-32b", "OPENROUTER_API_KEY_SECRET_ARN": Match.any_value(),
        "OPENROUTER_API_KEY": Match.absent()})}})
    t.resource_count_is("AWS::SecretsManager::Secret", 2)                      # origin header + OpenRouter key
    assert "bedrock:InvokeModel" not in str(t.to_json())


def test_fake_backend_needs_no_model_access():
    t = build("dynamodb", "fake")["api"]
    t.has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({"LLM_BACKEND": "fake"})}})
    body = str(t.to_json())
    assert "bedrock:InvokeModel" not in body and "OpenRouterApiKey" not in body


def test_selfhosted_backend_reads_its_credentials_from_secrets_manager():
    stacks = build("dynamodb", "selfhosted")
    t = stacks["api"]
    t.has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({
        "LLM_BACKEND": "selfhosted", "SELFHOSTED_BASE_URL": "https://llm.example.org/v1", "PRICE_IN_PER_M": "0.0",
        "SELFHOSTED_CREDENTIALS_SECRET_ARN": Match.any_value(), "LLM_MAX_INFLIGHT": "4", "TURN_LOCK_S": "180"})}, "Timeout": 180})
    body = str(t.to_json())
    assert "bedrock:InvokeModel" not in body and "OpenRouterApiKey" not in body and "CF-Access" not in body


def test_the_web_app_is_published_with_cache_headers(tmp_path):
    """index.html and the service worker are revalidated on every load; hashed assets are cached for a year."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    app = cdk.App(context={"@aws-cdk/core:defaultCrossStackReferences": "strong", **AZ})
    auth = AuthStack(app, "A", env=ENV, destroy=False)
    data = DataStack(app, "D", env=ENV, destroy=False, seed_demo_sites=False, user_store="dynamodb")
    api = ApiStack(app, "P", env=ENV, auth=auth, data=data, web_acl_arn=None, llm_backend="fake", model_id="x", daily_cap=5,
                   spend_economy_usd=1.0, spend_pause_usd=1.6, reserved_concurrency=0, alert_email=None, monthly_budget_usd=75,
                   frontend_dir=str(tmp_path))
    deployments = Template.from_stack(api).find_resources("Custom::CDKBucketDeployment")
    controls = sorted(str(d["Properties"].get("SystemMetadata", {}).get("cache-control")) for d in deployments.values())
    assert controls == ["no-cache", "public, max-age=31536000, immutable"], controls


def test_bedrock_backend_allows_exactly_one_model():
    t = build("postgres", "bedrock")["api"]
    t.has_resource_properties("AWS::IAM::Policy", {"PolicyDocument": {"Statement": Match.array_with([
        Match.object_like({"Action": "bedrock:InvokeModel",
                           "Resource": "arn:aws:bedrock:us-east-2::foundation-model/qwen.qwen3-32b-v1:0"})])}})
    t.resource_count_is("AWS::SecretsManager::Secret", 1)


def test_waf_and_cognito(templates):
    templates["waf"].has_resource_properties("AWS::WAFv2::WebACL", {"Scope": "CLOUDFRONT"})
    rules = next(iter(templates["waf"].find_resources("AWS::WAFv2::WebACL").values()))["Properties"]["Rules"]
    common = next(r for r in rules if r["Name"] == "AWSManagedRulesCommonRuleSet")
    assert common["Statement"]["ManagedRuleGroupStatement"]["RuleActionOverrides"][0]["Name"] == "SizeRestrictions_BODY"
    body = next(r for r in rules if r["Name"] == "BodySizeExceptMealPhoto")       # the 8 KB limit stays, but for the meal photo
    assert "Block" in body["Action"] and body["Statement"]["AndStatement"]["Statements"][0]["SizeConstraintStatement"]["Size"] == 8192
    assert body["Statement"]["AndStatement"]["Statements"][1]["NotStatement"]["Statement"]["ByteMatchStatement"]["SearchString"] == "/api/meals/photo"
    templates["auth"].has_resource_properties("AWS::Cognito::UserPoolGroup", {"GroupName": "admin"})
    templates["auth"].has_resource_properties("AWS::Cognito::UserPool", {"UsernameAttributes": ["email"]})
    templates["api"].resource_count_is("AWS::Budgets::Budget", 1)


def test_aurora_scales_to_zero_behind_the_data_api_with_no_nat(templates):
    t = templates["data"]
    t.has_resource("AWS::RDS::DBCluster", {"DeletionPolicy": "Snapshot", "Properties": Match.object_like({
        "Engine": "aurora-postgresql", "EnableHttpEndpoint": True, "StorageEncrypted": True, "DeletionProtection": True,
        "ServerlessV2ScalingConfiguration": {"MinCapacity": 0, "MaxCapacity": 2, "SecondsUntilAutoPause": 7200}})})
    for costly in ("AWS::EC2::NatGateway", "AWS::EC2::InternetGateway", "AWS::EC2::EIP"):
        t.resource_count_is(costly, 0)
    t.resource_count_is("Custom::Trigger", 1)                                   # schema migrations after each deploy
    t.resource_count_is("AWS::DynamoDB::Table", 2)   # sessions/counters + CMS inventory
    api = templates["api"]
    api.has_resource_properties("AWS::Lambda::Function", {"PackageType": "Image", "Environment": {"Variables": Match.object_like({
        "USER_STORE": "postgres", "PG_CLUSTER_ARN": Match.any_value(), "PG_SECRET_ARN": Match.any_value(), "PG_DATABASE": "foodpath"})},
        "VpcConfig": Match.absent()})
    api.has_resource_properties("AWS::IAM::Policy", {"PolicyDocument": {"Statement": Match.array_with([
        Match.object_like({"Action": Match.array_with(["rds-data:BeginTransaction", "rds-data:ExecuteStatement"])})])}})


def test_dynamodb_user_store_has_the_users_index_and_no_database():
    t = build("dynamodb")
    t["data"].resource_count_is("AWS::RDS::DBCluster", 0)
    t["data"].has_resource_properties("AWS::DynamoDB::Table", {"GlobalSecondaryIndexes": [Match.object_like({
        "IndexName": "GSI1", "Projection": {"ProjectionType": "INCLUDE", "NonKeyAttributes": ["created_at", "language"]}})]})
    t["api"].has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({"USER_STORE": "dynamodb"})}})


def test_registered_users_only_by_default(templates):
    templates["auth"].has_resource_properties("AWS::Cognito::UserPool", {"AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True}})
    templates["api"].has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({"REQUIRE_SIGN_IN": "1"})}})


def test_nutrition_answers_follow_the_flag(templates):
    templates["api"].has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({"NUTRITION_RECS_ENABLED": "0"})}})
    cfg = json.loads((Path(__file__).resolve().parents[1] / "cdk.json").read_text())["context"]
    assert cfg["nutritionQa"] is True          # on for the deployed app (owner's decision, 2026-11-09)


def test_cms_table_photos_and_least_privilege(templates):
    d, a = templates["data"], templates["api"]
    d.resource_count_is("AWS::DynamoDB::Table", 2)
    d.has_resource_properties("AWS::S3::Bucket", {"LifecycleConfiguration": {"Rules": [Match.object_like({"ExpirationInDays": 30})]},
                                                 "CorsConfiguration": Match.any_value()})
    a.has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({
        "CMS": "aws", "INVENTORY_TABLE": Match.any_value(), "PHOTO_BUCKET": Match.any_value(), "EXPORT_BUCKET": Match.any_value(),
        "CMS_MODEL_ID": "anthropic.claude-opus-5-5"})}})
    policy = json.dumps(a.find_resources("AWS::IAM::Policy"))
    for action in ("bedrock-mantle:CreateInference", "cognito-idp:AdminCreateUser", "cognito-idp:AdminGetUser"):
        assert action in policy
    fn = json.dumps(a.find_resources("AWS::CloudFront::Function"))
    assert "/cms/index.html" in fn


def test_cms_has_its_own_user_pool(templates):
    """CMS accounts and FoodPath accounts are separate: their own pool, no self sign-up, and the API may create users
    only in that pool (FoodPath's pool keeps just AdminDeleteUser, for account deletion)."""
    auth, api = templates["auth"], templates["api"]
    auth.resource_count_is("AWS::Cognito::UserPool", 2)
    auth.has_resource_properties("AWS::Cognito::UserPool", {"UserPoolName": Match.string_like_regexp("-cms$"),
                                                            "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True}})
    auth.has_resource_properties("AWS::Cognito::UserPoolGroup", {"GroupName": "admin", "Description": Match.string_like_regexp("CMS")})
    api.has_resource_properties("AWS::Lambda::Function", {"Environment": {"Variables": Match.object_like({
        "CMS_COGNITO_USER_POOL_ID": Match.any_value(), "CMS_COGNITO_CLIENT_ID": Match.any_value()})}})
    for policy in api.find_resources("AWS::IAM::Policy").values():
        for st in policy["Properties"]["PolicyDocument"]["Statement"]:
            actions = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            if "cognito-idp:AdminCreateUser" in actions:
                assert "CmsUsers" in json.dumps(st["Resource"]) and "Users" not in json.dumps(st["Resource"]).replace("CmsUsers", "")
