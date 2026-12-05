"""Builds adapters from the environment: the only module that knows about v1 vs v2 (design 5.4).

    Variable        v1 (launch)                       local dev            v2 (nationwide)
    LLM_BACKEND     openrouter (MODEL_ID=qwen/qwen3-32b, fake | openrouter   openrouter | bedrock
                    OPENROUTER_API_KEY[_FILE|_SECRET_ARN])
                    | bedrock (MODEL_ID, AWS_REGION)
                    | selfhosted (SELFHOSTED_BASE_URL, MODEL_ID,
                      SELFHOSTED_CREDENTIALS_FILE|_SECRET_ARN)
                    LLM_FALLBACK=openrouter: failed calls go to OpenRouter
                    (FALLBACK_MODEL_ID, OPENROUTER_API_KEY[_FILE|_SECRET_ARN])
    SITE_REPO       memory (SITES_URI = s3://...)     memory (file path)   postgis      (not implemented yet)
    SESSION_STORE   dynamodb (TABLE_NAME)             memory               redis | postgres (not implemented yet)
    USER_STORE      postgres (Aurora via Data API:        memory               postgres
                    PG_CLUSTER_ARN, PG_SECRET_ARN,
                    PG_DATABASE) | dynamodb
                    (DATABASE_URL = direct connection, e.g. a local Docker Postgres)
    QUOTA_STORE     dynamodb                          memory               redis        (not implemented yet)
    CRYPTO          kms (KMS_KEY_ID)                  local                kms
    AUTH            cognito (COGNITO_*)               local (ADMIN_*)      cognito
    CMS             aws (INVENTORY_TABLE, PHOTO_BUCKET,  memory | off         aws
                    EXPORT_BUCKET; see cms/services.py)
    METRICS         cloudwatch                        stdout               cloudwatch

Every variable is required: a deployment never falls back to in-memory or fake adapters by accident."""
from __future__ import annotations

from dataclasses import dataclass, field

from foodpath.core.config import EngineConfig
from foodpath.ports import TurnDeps


class ConfigError(RuntimeError):
    pass


@dataclass
class Settings:
    daily_cap: int = 500                     # /turn requests per UTC day (D14)
    session_per_minute: int = 10
    turn_lock_s: int = 60
    max_message_chars: int = 2000
    spend_economy_usd_day: float = 1.0       # above this: fewer samples
    spend_pause_usd_day: float = 1.6         # above this: 503 until tomorrow
    price_in_per_m: float = 0.155            # Qwen3 32B on Bedrock, $/M tokens (re-check pricing)
    price_out_per_m: float = 0.618
    heartbeat_s: float = 5.0
    history_days: int = 90                   # retention of history entries
    cors_origins: list[str] = field(default_factory=list)
    enable_docs: bool = False                # /docs and /openapi.json (local runs)
    origin_verify_secret: str = ""           # set behind CloudFront: requests without the matching header get 403
    require_sign_in: bool = False            # true: no guests; every endpoint but /api/health needs a signed-in user

    @classmethod
    def from_env(cls, env) -> "Settings":
        s = cls()
        for name, conv in (("daily_cap", int), ("session_per_minute", int), ("turn_lock_s", int), ("max_message_chars", int),
                           ("spend_economy_usd_day", float), ("spend_pause_usd_day", float), ("price_in_per_m", float),
                           ("price_out_per_m", float), ("heartbeat_s", float), ("history_days", int)):
            raw = env.get(name.upper())
            if raw is not None:
                setattr(s, name, conv(raw))
        s.cors_origins = [o for o in env.get("CORS_ORIGINS", "").split(",") if o]
        s.enable_docs = env.get("ENABLE_DOCS", "0") == "1"
        s.origin_verify_secret = env.get("ORIGIN_VERIFY_SECRET", "")
        s.require_sign_in = env.get("REQUIRE_SIGN_IN", "0") == "1"
        return s


@dataclass
class AppContainer:
    deps: TurnDeps
    cfg: EngineConfig
    settings: Settings
    verifier: object | None          # None = sign-in disabled (guests only); LocalAuth also has .login()
    delete_identity: object          # async (user_id) -> None: removes the Cognito user
    adapters: dict = field(default_factory=dict)   # selector -> choice, shown to admins
    geocoder: object | None = None   # adapters/geocode.Geocoder: the starting-point step
    cms: object | None = None        # cms/services.CmsServices: the pantry inventory CMS (CMS=off: None)


def _pick(env, var: str, options: dict):
    choice = env.get(var)
    if choice is None:
        raise ConfigError(f"{var} is not set (one of {sorted(options)})")
    if choice not in options:
        raise ConfigError(f"{var}={choice!r} is not supported (one of {sorted(options)})")
    return options[choice]()


def _v2(name: str):
    def fail():
        raise ConfigError(f"{name} is a v2 adapter and is not implemented yet (design section 9, phase 1-2)")
    return fail


def cognito_deleter(env):
    import asyncio
    import boto3
    idp = boto3.client("cognito-idp", region_name=env.get("AWS_REGION"))

    async def delete(user_id: str) -> None:
        # assumes the pool uses the `sub` as username (phone/email are aliases); otherwise look the user up by sub first
        await asyncio.to_thread(idp.admin_delete_user, UserPoolId=env["COGNITO_USER_POOL_ID"], Username=user_id)
    return delete


def nutrition_tables(env):
    """Pantry-guide reference data packaged with the code (foodpath/data/nutrition); FOOD_GUIDE=0 turns the guide off."""
    if env.get("FOOD_GUIDE", "1") == "0":
        return None
    from foodpath.adapters.nutrition_files import load
    return load()


def nutrition_qa(env):
    """Nutrition Q&A knowledge (core/nutrition_qa); off unless NUTRITION_RECS_ENABLED=1, which waits on clinical sign-off
    of the rule data. Off, nutrition questions still get a fixed reply instead of going into the search."""
    if env.get("NUTRITION_RECS_ENABLED", "0") != "1":
        return None
    from foodpath.adapters.nutrition_files import load_qa
    return load_qa()


def vision_reader(env, quota, settings, metrics=None):
    """VISION=openrouter: meal and pantry photos are read by a vision model on OpenRouter (VISION_MODEL_ID, default
    anthropic/claude-haiku-5.5), its cost counted in the daily spend limit. VISION=none (default): the CLIP reader for
    meal photos, and the CMS's own extractor setting (CMS_EXTRACTOR)."""
    mode = env.get("VISION", "none")
    if mode == "none":
        return None
    if mode != "openrouter":
        raise ConfigError(f"VISION={mode!r} is not supported (none | openrouter)")
    from foodpath.adapters.vision_openrouter import OpenRouterVision
    from .spend import SpendMeter
    return OpenRouterVision.from_env(env, meter=SpendMeter(quota, settings.spend_pause_usd_day, metrics))


def travel(env):
    """Walking and transit times: TRAVEL=google (Routes API), otp (OTP_URL), or estimate (from distance). Unset: otp
    when OTP_URL is set, else estimate."""
    choice = env.get("TRAVEL") or ("otp" if env.get("OTP_URL") else "estimate")
    from foodpath.adapters.otp import EstimatedTravel, OtpTravel
    if choice == "google":
        from foodpath.adapters.google_routes import GoogleTravel
        return GoogleTravel.from_env(env)
    if choice == "otp":
        return OtpTravel.from_env(env)
    if choice == "estimate":
        return EstimatedTravel()
    raise ConfigError(f"TRAVEL={choice!r} is not supported (google, otp or estimate)")


def build(env) -> AppContainer:
    from foodpath.adapters import memory_stores as M

    from foodpath.adapters.crypto import KmsEncryptor, LocalEncryptor
    crypto = _pick(env, "CRYPTO", {"kms": lambda: KmsEncryptor(env["KMS_KEY_ID"]), "local": LocalEncryptor})

    def dynamo(cls_name, *extra):
        def make():
            from foodpath.adapters import dynamodb
            return getattr(dynamodb, cls_name).from_env(env, *extra)
        return make

    def bedrock():
        from foodpath.adapters.llm_bedrock import BedrockLLM
        return BedrockLLM.from_env(env)

    def openrouter():
        from foodpath.adapters.llm_openrouter import OpenRouterLLM
        return OpenRouterLLM.from_env(env)

    def selfhosted():
        from foodpath.adapters.llm_selfhosted import SelfHostedLLM
        return SelfHostedLLM.from_env(env)

    def fake():
        from foodpath.adapters.llm_fake import FakeLLM
        return FakeLLM()

    def memory_sites():
        from foodpath.adapters.sites_memory import MemorySites
        return MemorySites.from_env(env)

    llm = _pick(env, "LLM_BACKEND", {"openrouter": openrouter, "bedrock": bedrock, "selfhosted": selfhosted, "fake": fake})
    if env.get("LLM_FALLBACK", "none") == "openrouter":
        # the self-hosted server can be down (one machine behind a tunnel): its failed calls go to OpenRouter instead
        from foodpath.adapters.llm_fallback import FallbackLLM
        from foodpath.adapters.llm_openrouter import OpenRouterLLM
        backup = OpenRouterLLM.from_env({**env, "MODEL_ID": env.get("FALLBACK_MODEL_ID", "qwen/qwen3-32b"),
                                         "LLM_MAX_INFLIGHT": env.get("FALLBACK_MAX_INFLIGHT", "16")})
        llm = FallbackLLM(llm, backup, cooldown_s=float(env.get("LLM_FALLBACK_COOLDOWN_S", "60")))
    elif env.get("LLM_FALLBACK", "none") != "none":
        raise ConfigError(f"LLM_FALLBACK={env['LLM_FALLBACK']!r} is not supported (none or openrouter)")
    sites = _pick(env, "SITE_REPO", {"memory": memory_sites, "postgis": _v2("PostgisSites")})
    sessions = _pick(env, "SESSION_STORE", {"memory": M.MemorySessions, "dynamodb": dynamo("DynamoSessions"),
                                            "postgres": _v2("PgSessions"), "redis": _v2("RedisSessions")})
    def postgres(cls_name):
        def make():
            from foodpath.adapters import postgres as pg
            if "pg" not in shared:
                shared["pg"] = pg.executor_from_env(env)
            return getattr(pg, cls_name)(shared["pg"], crypto)
        return make

    shared: dict = {}
    plans = _pick(env, "USER_STORE", {"memory": M.MemoryPlans, "dynamodb": dynamo("DynamoPlans", crypto), "postgres": postgres("PgPlans")})
    history = _pick(env, "USER_STORE", {"memory": M.MemoryHistory, "dynamodb": dynamo("DynamoHistory", crypto),
                                        "postgres": postgres("PgHistory")})
    meals = _pick(env, "USER_STORE", {"memory": M.MemoryMeals, "dynamodb": dynamo("DynamoMeals", crypto), "postgres": postgres("PgMeals")})
    users = _pick(env, "USER_STORE", {"memory": lambda: M.MemoryUsers(plans, history, meals), "dynamodb": dynamo("DynamoUsers", crypto),
                                      "postgres": postgres("PgUsers")})
    quota = _pick(env, "QUOTA_STORE", {"memory": M.MemoryQuota, "dynamodb": dynamo("DynamoQuota"), "redis": _v2("RedisQuota")})

    def cloudwatch():
        from foodpath.adapters.metrics import CloudWatchMetrics
        return CloudWatchMetrics(base_dims={"service": env.get("SERVICE_NAME", "foodpath")})

    def stdout():
        from foodpath.adapters.metrics import StdoutMetrics
        return StdoutMetrics()

    metrics = _pick(env, "METRICS", {"cloudwatch": cloudwatch, "stdout": stdout})

    async def no_identity(_user_id):
        return None

    def cognito():
        from foodpath.adapters.auth_cognito import CognitoVerifier
        return CognitoVerifier.from_env(env)

    def local():
        from foodpath.adapters.auth_cognito import LocalAuth
        return LocalAuth.from_env(env)

    verifier = _pick(env, "AUTH", {"cognito": cognito, "local": local, "none": lambda: None})
    delete_identity = no_identity
    if env.get("AUTH") == "cognito":
        delete_identity = cognito_deleter(env)

    if hasattr(llm, "backup"):
        llm.metrics = metrics            # FallbackLLM: count each switch to the backup
    settings = Settings.from_env(env)
    vision = vision_reader(env, quota, settings, metrics)
    deps = TurnDeps(llm=llm, sites=sites, sessions=sessions, users=users, plans=plans, quota=quota, crypto=crypto, metrics=metrics,
                    history=history, travel=travel(env),

                    nutrition=nutrition_tables(env), nutrition_qa=nutrition_qa(env), meals=meals, vision=vision)
    selectors = ("LLM_BACKEND", "SITE_REPO", "SESSION_STORE", "USER_STORE", "QUOTA_STORE", "CRYPTO", "AUTH", "METRICS")
    from foodpath.adapters.geocode import Geocoder
    from foodpath.cms import services as cms_services
    return AppContainer(deps=deps, cfg=EngineConfig.from_env(env), settings=settings, verifier=verifier,
                        delete_identity=delete_identity, adapters={k: env[k] for k in selectors} | {"CMS": env.get("CMS", "off")},
                        geocoder=Geocoder.from_env(env), cms=cms_services.from_env(env, vision=vision))
