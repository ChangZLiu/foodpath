"""API + edge (design 4.1, D1/D3/D12/D15): the backend container image on Lambda behind a response-streaming function
URL, fronted by CloudFront. CloudFront serves the static app from a private bucket (origin access control) and
forwards /api/* to the function URL with a secret header that the app checks; the function URL itself is public
because OAC on Lambda URLs requires every POST client to send a SHA-256 of the body, which browsers do not."""
from __future__ import annotations

from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_cloudfront as cf
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cloudwatch as cw
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

from .auth import ADMIN_GROUP, AuthStack
from .data import BACKEND, CODE_EXCLUDE, DataStack

PLACEHOLDER = """<!doctype html><meta charset="utf-8"><title>FoodPath</title>
<p>FoodPath is deployed. The web app has not been uploaded yet; the API is at <code>/api/health</code>.</p>"""


class ApiStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, auth: AuthStack, data: DataStack, web_acl_arn: str | None, model_id: str,
                 daily_cap: int, spend_economy_usd: float, spend_pause_usd: float, reserved_concurrency: int,
                 alert_email: str | None, monthly_budget_usd: float, frontend_dir: str | None, require_sign_in: bool = True,
                 nutrition_qa: bool = False,
                 llm_backend: str = "openrouter", price_in_per_m: float = 0.08, price_out_per_m: float = 0.28,
                 selfhosted_base_url: str | None = None, llm_fallback: str | None = None,
                 fallback_model_id: str = "qwen/qwen3-32b", travel: str | None = None, otp_url: str | None = None, cms: bool = True,
                 cms_model_id: str = "anthropic.claude-opus-5-5", cms_fallback_model_id: str = "anthropic.claude-opus-4-8",
                 vision: str | None = None, vision_model_id: str = "anthropic/claude-haiku-5.5",
                 cms_frontend_dir: str | None = None, cors_origins: tuple[str, ...] = ("capacitor://localhost", "https://localhost"), **kw) -> None:
        super().__init__(scope, cid, **kw)

        origin_secret = sm.Secret(self, "OriginVerify", description="Header value CloudFront sends to the FoodPath API origin",
                                  generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=48))
        secret_value = origin_secret.secret_value.unsafe_unwrap()   # a CloudFormation dynamic reference, resolved at deploy

        if llm_backend not in ("openrouter", "bedrock", "selfhosted", "fake"):
            raise ValueError("llmBackend must be openrouter, bedrock, selfhosted or fake")
        if llm_backend == "selfhosted":
            if not selfhosted_base_url:
                raise ValueError("llmBackend=selfhosted needs -c selfHostedBaseUrl=https://.../v1")
            if llm_fallback != "openrouter":
                price_in_per_m = price_out_per_m = 0.0    # your own server: no per-token bill (the daily turn cap still applies)
            # with the OpenRouter fallback every token is priced as OpenRouter's, so the spend breaker still holds when the
            # server is down (it over-counts while the server is up)
        llm_env = {"LLM_BACKEND": llm_backend, "MODEL_ID": model_id, "LLM_MAX_INFLIGHT": "4" if llm_backend == "selfhosted" else "16",
                   "PRICE_IN_PER_M": str(price_in_per_m), "PRICE_OUT_PER_M": str(price_out_per_m)}
        turn_s = 180
        selfhosted_creds = None
        if llm_backend == "selfhosted":
            # created with a placeholder; put the JSON {"api_key", "headers"} in once (README); read at cold start, never in env
            selfhosted_creds = sm.Secret(self, "SelfHostedCredentials", description="Bearer token and Cloudflare Access headers for the self-hosted model",
                                         generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=16))
            # five drafts per step and the normal deadlines: the tuned server (llama.cpp -np 4, ~100 tokens/s per request)
            # runs a full turn in 2-12 s. A slow server needs ENGINE_S_DRAWS_*=0 and longer SELFHOSTED_*_S instead.
            llm_env.update(SELFHOSTED_BASE_URL=selfhosted_base_url, SELFHOSTED_CREDENTIALS_SECRET_ARN=selfhosted_creds.secret_arn,
                           SELFHOSTED_TIMEOUT_S="40", SELFHOSTED_DEADLINE_S="50")
            cdk.CfnOutput(self, "SelfHostedCredentialsSecretArn", value=selfhosted_creds.secret_arn)
        if travel not in (None, "", "google", "otp", "estimate"):
            raise ValueError("travel must be google, otp or estimate")
        google_key = None
        if travel == "google":
            # Google Maps Routes API for walking and transit times (adapters/google_routes.py): created with a placeholder;
            # put the real key in once (README); read at cold start, never in env. A placeholder key: times estimated.
            google_key = sm.Secret(self, "GoogleMapsApiKey", description="Google Maps Platform key (Routes API) for the FoodPath API",
                                   generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=16))
            llm_env.update(TRAVEL="google", GOOGLE_MAPS_API_KEY_SECRET_ARN=google_key.secret_arn)
            cdk.CfnOutput(self, "GoogleMapsKeySecretArn", value=google_key.secret_arn)
            otp_url = None
        otp_creds = None
        if otp_url:
            # OpenTripPlanner (walking and transit times) on a server you run, e.g. behind Cloudflare Access like the
            # model: put {"headers": {...}} in once; without otpUrl the API estimates travel times from distance
            otp_creds = sm.Secret(self, "OtpCredentials", description="Headers for the FoodPath OpenTripPlanner server",
                                  generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=16))
            llm_env.update(OTP_URL=otp_url, OTP_CREDENTIALS_SECRET_ARN=otp_creds.secret_arn)
            cdk.CfnOutput(self, "OtpCredentialsSecretArn", value=otp_creds.secret_arn)
        if llm_fallback not in (None, "", "none", "openrouter"):
            raise ValueError("llmFallback must be openrouter or none")
        fallback = llm_backend == "selfhosted" and llm_fallback == "openrouter"
        openrouter_key = None
        if vision not in (None, "", "none", "openrouter"):
            raise ValueError("vision must be openrouter or none")
        if vision == "openrouter":
            # meal and pantry photos read by a vision model on OpenRouter (adapters/vision_openrouter.py), with the chat key
            if llm_backend != "openrouter" and not fallback:
                raise ValueError("vision=openrouter needs the OpenRouter key (llmBackend openrouter, or llmFallback openrouter)")
            llm_env.update(VISION="openrouter", VISION_MODEL_ID=vision_model_id)
        if llm_backend == "openrouter" or fallback:
            # created with a placeholder; put the real key in once (README) — it is read at cold start, never in env
            openrouter_key = sm.Secret(self, "OpenRouterApiKey", description="OpenRouter API key for the FoodPath API",
                                       generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=16))
            llm_env["OPENROUTER_API_KEY_SECRET_ARN"] = openrouter_key.secret_arn
            if fallback:     # calls the self-hosted server fails go to OpenRouter (adapters/llm_fallback.py)
                llm_env.update(LLM_FALLBACK="openrouter", FALLBACK_MODEL_ID=fallback_model_id)
            cdk.CfnOutput(self, "OpenRouterKeySecretArn", value=openrouter_key.secret_arn)

        fn = lambda_.DockerImageFunction(
            self, "Api", description="FoodPath API (FastAPI via Lambda Web Adapter)",
            code=lambda_.DockerImageCode.from_image_asset(str(BACKEND), platform=ecr_assets.Platform.LINUX_AMD64,
                                                          exclude=[e for e in CODE_EXCLUDE if not e.startswith("Dockerfile") and e != "models"]),   # the image has the meal-photo model
            architecture=lambda_.Architecture.X86_64, memory_size=1024, timeout=cdk.Duration.seconds(turn_s),   # a turn: up to ~3 model stages, each within the adapter's deadline
            reserved_concurrent_executions=reserved_concurrency or None,
            log_group=logs.LogGroup(self, "ApiLogs", retention=logs.RetentionDays.ONE_MONTH, removal_policy=cdk.RemovalPolicy.DESTROY),
            environment={
                **llm_env,
                "SITE_REPO": "memory", "SITES_URI": f"s3://{data.sites_bucket.bucket_name}/sites",
                "SESSION_STORE": "dynamodb", "QUOTA_STORE": "dynamodb", "TABLE_NAME": data.table.table_name,
                "USER_STORE": data.user_store, **(data.pg_env if data.cluster else {}),
                "CRYPTO": "kms", "KMS_KEY_ID": data.key.key_arn,
                "AUTH": "cognito", "COGNITO_USER_POOL_ID": auth.pool.user_pool_id, "COGNITO_CLIENT_ID": auth.client.user_pool_client_id,
                "ADMIN_GROUP": ADMIN_GROUP, "METRICS": "cloudwatch", "SERVICE_NAME": "foodpath",
                "DAILY_CAP": str(daily_cap), "SPEND_ECONOMY_USD_DAY": str(spend_economy_usd), "SPEND_PAUSE_USD_DAY": str(spend_pause_usd),
                "ORIGIN_VERIFY_SECRET": secret_value,
                # the phone apps (Capacitor) run at capacitor://localhost (iOS) and https://localhost (Android) and call the API cross-origin (Bearer header, no cookies)
                "CORS_ORIGINS": ",".join(cors_origins), "REQUIRE_SIGN_IN": "1" if require_sign_in else "0",
                "NUTRITION_RECS_ENABLED": "1" if nutrition_qa else "0",     # off until clinical sign-off of the rule data
                "TURN_LOCK_S": str(turn_s),   # one turn in flight per conversation, for as long as a turn can run
                **({"CMS": "aws", "INVENTORY_TABLE": data.inventory_table.table_name, "PHOTO_BUCKET": data.photo_bucket.bucket_name,
                    "EXPORT_BUCKET": data.sites_bucket.bucket_name, "CMS_MODEL_ID": cms_model_id,
                    "CMS_FALLBACK_MODEL_ID": cms_fallback_model_id, "CMS_COGNITO_USER_POOL_ID": auth.cms_pool.user_pool_id,
                    "CMS_COGNITO_CLIENT_ID": auth.cms_client.user_pool_client_id} if cms else {"CMS": "off"})})

        # least privilege (design 7): this table, this database (Data API only), this key, the sites prefix, one model or the
        # OpenRouter key secret, one pool
        data.table.grant_read_write_data(fn)
        if data.cluster:
            data.cluster.grant_data_api_access(fn)
        data.key.grant_encrypt_decrypt(fn)
        data.sites_bucket.grant_read(fn, "sites/*")
        if openrouter_key is not None:
            openrouter_key.grant_read(fn)
        if selfhosted_creds is not None:
            selfhosted_creds.grant_read(fn)
        if otp_creds is not None:
            otp_creds.grant_read(fn)
        if google_key is not None:
            google_key.grant_read(fn)
        if llm_backend == "bedrock":
            fn.add_to_role_policy(iam.PolicyStatement(actions=["bedrock:InvokeModel"],
                                                      resources=[f"arn:aws:bedrock:{self.region}::foundation-model/{model_id}"]))
        fn.add_to_role_policy(iam.PolicyStatement(actions=["cognito-idp:AdminDeleteUser"], resources=[auth.pool.user_pool_arn]))
        if cms:
            # pantry inventory CMS: its table, its photos, the published snapshot, staff invitations, and the photo reader
            # (Claude in Amazon Bedrock, the bedrock-mantle endpoint). Scoped by action: narrow the resource to the model ARNs
            # once their bedrock-mantle ARN format is confirmed in your account (IAM console > policy simulator)
            data.inventory_table.grant_read_write_data(fn)
            data.photo_bucket.grant_read_write(fn, "photos/*")
            data.sites_bucket.grant_put(fn, "inventory/*")
            data.sites_bucket.grant_read(fn, "inventory/*")
            # CMS accounts: only in the CMS's own pool (registering from an invite link); none on FoodPath's pool
            fn.add_to_role_policy(iam.PolicyStatement(
                actions=["cognito-idp:AdminGetUser", "cognito-idp:AdminCreateUser", "cognito-idp:AdminSetUserPassword",
                         "cognito-idp:AdminDeleteUser"],
                resources=[auth.cms_pool.user_pool_arn]))
            fn.add_to_role_policy(iam.PolicyStatement(
                actions=["bedrock-mantle:CreateInference"],
                resources=["*"]))

        url = fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.NONE, invoke_mode=lambda_.InvokeMode.RESPONSE_STREAM)

        # ----- edge -----
        web_bucket = s3.Bucket(self, "Web", block_public_access=s3.BlockPublicAccess.BLOCK_ALL, encryption=s3.BucketEncryption.S3_MANAGED,
                               enforce_ssl=True, removal_policy=cdk.RemovalPolicy.DESTROY, auto_delete_objects=True)
        # Authorization must be part of the cache key for CloudFront to forward it on GET; TTLs of 0 (and the app's
        # Cache-Control: no-store) mean nothing is actually cached
        api_cache = cf.CachePolicy(self, "ApiNoCache", comment="FoodPath API: forward Authorization, never cache",
                                   default_ttl=cdk.Duration.seconds(0), min_ttl=cdk.Duration.seconds(0), max_ttl=cdk.Duration.seconds(1),
                                   header_behavior=cf.CacheHeaderBehavior.allow_list("Authorization"),
                                   query_string_behavior=cf.CacheQueryStringBehavior.all(), cookie_behavior=cf.CacheCookieBehavior.none())
        api_origin = origins.FunctionUrlOrigin(url, custom_headers={"X-Origin-Verify": secret_value},
                                               read_timeout=cdk.Duration.seconds(60))
        # client-side routes (/chat, /plan, ...) have no object in the bucket: serve the app shell. A viewer-request
        # function rather than distribution error responses, which would also rewrite the API's own 403/404s
        # the staff CMS app lives under /cms/ with its own shell
        spa_rewrite = cf.Function(self, "SpaRewrite", runtime=cf.FunctionRuntime.JS_2_0, code=cf.FunctionCode.from_inline(
            "function handler(event) { var r = event.request; if (r.uri.indexOf('.') === -1) {"
            " r.uri = (r.uri === '/cms' || r.uri.indexOf('/cms/') === 0) ? '/cms/index.html' : '/index.html'; } return r; }"))
        dist = cf.Distribution(
            self, "Cdn", comment="FoodPath", default_root_object="index.html", web_acl_id=web_acl_arn,
            price_class=cf.PriceClass.PRICE_CLASS_100, http_version=cf.HttpVersion.HTTP2_AND_3,
            default_behavior=cf.BehaviorOptions(origin=origins.S3BucketOrigin.with_origin_access_control(web_bucket),
                                                viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                                                cache_policy=cf.CachePolicy.CACHING_OPTIMIZED,
                                                function_associations=[cf.FunctionAssociation(
                                                    function=spa_rewrite, event_type=cf.FunctionEventType.VIEWER_REQUEST)]),
            additional_behaviors={"/api/*": cf.BehaviorOptions(
                origin=api_origin, viewer_protocol_policy=cf.ViewerProtocolPolicy.HTTPS_ONLY, allowed_methods=cf.AllowedMethods.ALLOW_ALL,
                cache_policy=api_cache, origin_request_policy=cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER, compress=False)})
        if frontend_dir and not (Path(frontend_dir) / "index.html").is_file():
            raise ValueError(f"frontendDir={frontend_dir!r} has no index.html: build the app first (cd frontend && npm run build:aws)")
        if frontend_dir:
            # Hashed build files never change under the same name: cache them for a year. Everything else (index.html,
            # the service worker, the manifest, icons) must be revalidated, or browsers keep showing the previous release
            # after a deploy (seen: the Account page without the password section). prune=False on both, so neither
            # deletes the other's files; old hashed files stay (small) until a later cleanup.
            hashed = s3deploy.BucketDeployment(
                self, "WebAssets", destination_bucket=web_bucket, prune=False, sources=[s3deploy.Source.asset(frontend_dir)],
                exclude=["*"], include=["assets/*"],
                cache_control=[s3deploy.CacheControl.from_string("public, max-age=31536000, immutable")])
            shell = s3deploy.BucketDeployment(
                self, "WebContent", destination_bucket=web_bucket, prune=False, sources=[s3deploy.Source.asset(frontend_dir)],
                exclude=["assets/*"], cache_control=[s3deploy.CacheControl.no_cache()],
                distribution=dist, distribution_paths=["/*"])
            shell.node.add_dependency(hashed)       # the new index.html only goes live once the files it names are there
        else:
            s3deploy.BucketDeployment(self, "WebContent", destination_bucket=web_bucket, distribution=dist, distribution_paths=["/*"],
                                      sources=[s3deploy.Source.data("index.html", PLACEHOLDER)])
        if cms_frontend_dir and not (Path(cms_frontend_dir) / "index.html").is_file():
            raise ValueError(f"cmsFrontendDir={cms_frontend_dir!r} has no index.html: build it first (cd cms-frontend && npm run build)")
        if cms_frontend_dir:
            # same split as the main app: hashed assets cached for a year, the shell revalidated on every load
            cms_hashed = s3deploy.BucketDeployment(
                self, "CmsAssets", destination_bucket=web_bucket, destination_key_prefix="cms/", prune=False,
                sources=[s3deploy.Source.asset(cms_frontend_dir)], exclude=["*"], include=["assets/*"],
                cache_control=[s3deploy.CacheControl.from_string("public, max-age=31536000, immutable")])
            cms_shell = s3deploy.BucketDeployment(
                self, "CmsContent", destination_bucket=web_bucket, destination_key_prefix="cms/", prune=False,
                sources=[s3deploy.Source.asset(cms_frontend_dir)], exclude=["assets/*"], cache_control=[s3deploy.CacheControl.no_cache()],
                distribution=dist, distribution_paths=["/cms/*"])
            cms_shell.node.add_dependency(cms_hashed)

        # ----- operations -----
        cw.Alarm(self, "ApiErrors", metric=fn.metric_errors(period=cdk.Duration.minutes(5)), threshold=5, evaluation_periods=1,
                 treat_missing_data=cw.TreatMissingData.NOT_BREACHING, alarm_description="FoodPath API Lambda errors")
        if alert_email:
            budgets.CfnBudget(self, "MonthlyBudget", budget=budgets.CfnBudget.BudgetDataProperty(
                budget_name=f"{cid}-monthly", budget_type="COST", time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=monthly_budget_usd, unit="USD")),
                notifications_with_subscribers=[budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(comparison_operator="GREATER_THAN", notification_type=kind,
                                                                       threshold=pct, threshold_type="PERCENTAGE"),
                    subscribers=[budgets.CfnBudget.SubscriberProperty(address=alert_email, subscription_type="EMAIL")])
                    for kind, pct in (("ACTUAL", 80), ("FORECASTED", 100))])

        cdk.CfnOutput(self, "Url", value=f"https://{dist.distribution_domain_name}")
        if cms:
            cdk.CfnOutput(self, "CmsUrl", value=f"https://{dist.distribution_domain_name}/cms/")
        cdk.CfnOutput(self, "FunctionName", value=fn.function_name)
