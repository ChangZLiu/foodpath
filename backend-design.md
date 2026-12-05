
# FoodPath Backend — Design Plan
​
Status: draft for review · 2026-10-29
​
This document covers the FoodPath backend: the `/turn` assistant, site search, user accounts and saved plans,
with an emphasis on cost. It records every option we considered and why we chose what we did. It also describes
how to structure the code so that moving from the launch setup (serverless) to a nationwide setup (ECS + RDS) is a
change of configuration and adapters, not a rewrite.
​
---
​
## 1. Summary
​
| | **v1 — launch (serverless)** | **v2 — nationwide (containers + relational DB)** |
|---|---|---|
| Capacity (section 2a) | **≈ 1–2k MAU, 500 turns/day (cap), burst 50 TPS** | **≈ 1M MAU, ≈ 525k turns/day, 100 TPS sustained peak, burst 200 TPS** |
| Edge | CloudFront + WAF | same |
| Auth | Cognito user pool (optional sign-in; guests welcome) | same |
| Compute | **Lambda** (container image, function URL) | **ECS Fargate (ARM)** behind a private ALB |
| Assistant model | Bedrock, Qwen3 32B on-demand | same (or as re-evaluated) |
| Site data | normalized file in S3, searched in memory | **RDS PostgreSQL + PostGIS** |
| Sessions, users, plans, counters | **DynamoDB** (single table) | **RDS PostgreSQL** (+ ElastiCache Redis for rate limits) |
| Network | no VPC | VPC, private subnets, VPC endpoints |
| Est. cost/month | **≈ $60–70**, ~75% of it Bedrock | infra ≈ $1.5–5k (≈ $0.5–1k before Cognito MAU charges) + Bedrock ≈ $20–49k |
​
**Main principle:** the assistant **core** is plain Python with no AWS imports. It talks to the outside world
through a small set of **ports** (interfaces). v1 and v2 are two sets of **adapters** behind the same ports, both
shipped in the **same container image**. Moving to v2 is configuration plus a data migration (section 9).
​
---
​
## 2. Requirements and assumptions
​
**Functional**
- `/turn`: one person message in; one of {question with reason, knowledge answer with sources, plan} out. This
  follows the fan-out workflow from the research repo (intake → access/schedule/logistics receivers → joint
  interpretations → controller → retriever).
- Status updates streamed while a turn runs ("Checking places and hours…").
- Guest use with no registration. Optional sign-in to keep preferences and saved plans.
- Site search by category, location, schedule, intake method, documents and eligibility.
- Ingestion of raw site data (S3 drop → normalized data). Later, a provider CMS (Phase 3).
​
**Non-functional**
- Cost first. At launch: bursts up to 50 turns/s, at most 500 turns/day.
- Privacy: health details are encrypted, never logged and left off shared cards by default. No server-side storage
  of conversation text beyond the session TTL.
- Availability: no single-AZ dependency. Degrade gracefully when the model is throttled.
- Accessibility and latency: target p50 < 6 s per turn and p95 < 15 s, with streaming starting within about 1 s.
​
**Measured baseline** (`demo/turn_demo.py`, Qwen3 32B on Bedrock, us-west-2, 2026-10-28): 3 turns in 11.6 s
(2.9 / 5.2 / 3.4 s). 53 model calls (~18 per turn). ~9.1k input and 2.7k output tokens per turn, ≈ $0.0031 per
turn. Receivers used about 55% of the tokens. A single run is not a latency distribution; see section 12.
​
​
## 2a. Capacity targets: v1 vs v2
​
### Definitions
- **Turn**: one `/turn` request (one person message → one reply). A conversation is ≈ 3.5 turns (measured: 3).
- **TPS**: turns per second. *Sustained peak* = the average over the busiest 15 minutes of a meal hour. *Burst* =
  the highest 1-second rate the system must absorb without errors.
- **In-flight turns** = TPS × turn duration (≈ 3.9 s measured; plan with 4 s).
- **Model calls per turn** ≈ 18 at paper defaults (5 intake + up to 15 receivers − cache hits + 1–2 helpers);
  ≈ 8 with greedy-only receivers.
​
### Targets
​
| | **v1 launch** | **v1 stretch** (same code, cap raised) | **v2 nationwide** |
|---|---|---|---|
| Monthly active users (guests + signed-in) | **≈ 1–2k** | ≈ 100–200k | **≈ 1M** |
| Daily active users | **≈ 140** | ≈ 17k | **≈ 150k** |
| Signed-in accounts (Cognito MAU) | ≤ 10k (free allowance) | ≤ 40k | ≈ 200k (assume 20% sign in) |
| Turns per day | **500 (hard cap)** | ≤ 60k (cost break-even) | **≈ 525k** |
| Turns per month | ≈ 15k | ≤ 1.8M | ≈ 15.8M |
| Sustained peak TPS | **≈ 0.05** (500 turns spread over 3 meal hours) | ≈ 5 | **≈ 100** |
| Burst TPS | **50** | 50–100 | **200** |
| In-flight turns at burst | ≈ 200 | ≈ 200–400 | ≈ 800 |
| Model calls/s at burst (paper defaults) | ≈ 900 | ≈ 900–1,800 | ≈ 3,600 (≈ 1,600 greedy-only receivers) |
| Sites in the dataset | ≈ 4k (one state) | ≈ 4k–20k | ≈ 0.5–1M (all states) |
| Regions / availability | 1 region, multi-AZ managed services | same | 1 region multi-AZ; DR region optional |
| Latency target (p50 / p95) | 6 s / 15 s | same | same |
| Est. infra cost/month | ≈ $15–25 | ≈ $60–120 | ≈ $1.5–5k (incl. Cognito MAU charges) |
| Est. Bedrock/month (≈ $0.0031/turn) | ≈ $46 | ≤ $5.6k | ≈ $49k (≈ $20–25k with the model-cost levers) |
​
**How the v2 numbers are derived** (change any input and recompute):
1. 1M MAU → 150k DAU (15% daily) × 1 conversation × 3.5 turns ≈ **525k turns/day**.
2. 70% of turns fall in 3 meal hours → 367k turns / 10,800 s ≈ **34 TPS average** in meal hours.
3. Peak-to-average within meal hours ×3 → **≈ 100 TPS sustained peak**. Headroom ×2 for bursts → **200 TPS**.
4. In-flight: 200 × 4 s = **800 turns**. Model calls: 200 × 18 = **3,600/s**.
​
### What limits each tier
​
| Limit | v1 | v2 | How to raise it |
|---|---|---|---|
| **Bedrock quota (RPM/TPM)** | binding at the 50 TPS burst (≈ 54k calls/min, ≈ 35M tokens/min) | binding (≈ 216k calls/min at burst) | request quota increases early; greedy-only receivers (−55% calls); cross-region inference or provisioned throughput if the model supports it; queue bursts with concurrency caps instead of failing |
| **Compute concurrency** | Lambda reserved concurrency (set 200; account default 1,000 ≈ 250 TPS ceiling) | ECS tasks: ~50 ms CPU per turn → 1 vCPU ≈ 12 TPS at 60% utilization → 100 TPS ≈ 9 vCPU, 200 TPS ≈ 18 vCPU (≈ 40 in-flight turns per 1-vCPU task) | raise reserved concurrency (v1); scheduled + target-tracking scaling, Spot for burst tasks (v2) |
| **Site search** | in memory; ~16 interpretations × 1–2 needs ≈ 32 searches per turn are µs–ms each | 32 SQL queries per turn × 200 TPS = 6,400 queries/s is too many → **two-stage search**: one PostGIS query per turn fetches candidates (category ∈ needs, within region or radius), then all interpretations are filtered in memory | per-state routing; read replicas; cache candidate sets per (category, county) for minutes |
| **Session store** | DynamoDB on-demand (scales automatically) | ≈ 2 writes per turn → 400 writes/s at burst: Postgres can, but Redis is cheaper on the hot path | sessions in Redis (TTL 24 h); users/plans stay in Postgres |
| **Cost guardrail** | daily cap (500) | per-session and global limits + spend circuit breaker (no fixed daily cap) | raise caps in steps (section 9) |
​
**What changes between tiers:** v1 → v1 stretch is a **configuration change** (raise the daily cap and reserved
concurrency, request Bedrock quota). v1 stretch → v2 is the **migration in section 9**, needed when cost
(break-even ≈ 1.8M turns/month), data size (national sites) or provider editing require containers and a
relational database.
​
---
​
## 3. Decision log (options considered)
​
Prices are approximate. Fargate and Lambda were checked on 2026-10-29; Bedrock Qwen3 32B and gpt-oss figures are
from the pricing page's Sydney table. Re-check everything in the AWS Pricing Calculator before committing.
​
| # | Decision | Options considered | Chosen | Why | Revisit when |
|---|---|---|---|---|---|
| D1 | Compute for `/turn` | Lambda · ECS Fargate · EC2 | **Lambda (v1)** → **Fargate ARM (v2)** | At 500 turns/day: Lambda ≈ $0–0.40/month compute vs Fargate ≈ $40–60 + ALB $18 (it must be pre-provisioned for the 50/s burst) vs EC2 ≈ $30–50 + ALB, with the most ops work. A turn is I/O-bound (~4 s waiting on Bedrock, ~50 ms CPU). Lambda bills the wait per request; a server multiplexes waits. Break-even ≈ 1.8M turns/month (≈ 5 turns/s over 3 meal hours) | sustained traffic above the break-even, or a need for long-lived connections |
| D2 | Session state | in-memory in the process · external store | **external store** (DynamoDB v1, Postgres v2) | the research loop keeps state in memory and *pulls* replies (`env.ask_user`); a web API must persist state between requests. In-memory state breaks on scale-in, restarts and Lambda | never; always external |
| D3 | Long turns vs timeouts | synchronous request · submit + poll · streaming (SSE) | **SSE streaming** (fallback: submit + poll) | CloudFront waits ~30 s by default for origin bytes; a silent 40 s turn fails. Status events every few seconds keep the connection alive and drive the UI's progress text | if a client cannot stream |
| D4 | Model hosting | Bedrock on-demand · Custom Model Import (exact Qwen3-8B) · self-hosted GPU | **on-demand Qwen3 32B** | per-token billing, no idle cost, no cold start. Import bills ≈ $0.057 per model unit per minute in 5-minute windows (≈ $0.29–0.57 per sparse conversation vs ≈ $0.04 on-demand) and cold-starts after 5 idle minutes. Import is better only for steady load (≈ 86 conversations/hour per model unit) or exact paper reproduction | batch evaluations (use import), or very high steady load |
| D5 | Model choice | Qwen3 32B · gpt-oss-20b · Ministral 8B · Claude Haiku 4.5 · Nova | **Qwen3 32B** | same family as the paper's Qwen3-8B, so the least prompt re-tuning; $0.155/$0.618 per M tokens. gpt-oss-20b is about half the price but a different family, a reasoning model, and needs re-validation. Haiku is the most reliable but 5–8× the cost (candidate for intake only) | after the evaluation harness compares accuracy per dollar |
| D6 | Sampling | 1 greedy + 4 sampled for every role · reduced | **configurable; start at paper defaults; then test greedy-only receivers** | sampling measures uncertainty (needed for disagreement questions). Receiver values are fixed by code, so receiver sampling only varies obligations; greedy-only receivers save ~40–45% of tokens | per evaluation results |
| D7 | Site data store | PostGIS · in-memory file · OpenSearch | **in-memory file (v1)** → **PostGIS (v2)** | ~4k sites (the Indiana 211 snapshot has 3,971 rows) fit in memory; no DB server, no VPC. PostGIS adds radius search, joins and provider edits at national scale | > ~100k sites, radius search, provider CMS |
| D8 | Users / plans / sessions DB | RDS · DynamoDB · Cognito attributes | **DynamoDB (v1)** → **Postgres (v2)** | v1 access patterns are key lookups; DynamoDB costs pennies and needs no VPC. RDS costs ≥ $13/month idle plus NAT/endpoints. Cognito attributes are not an app database | when the relational DB exists for sites (v2): consolidate |
| D9 | Authentication | Cognito · own auth · third-party IdP | **Cognito user pool** | managed sign-up, codes, lockout and tokens; never store passwords or codes ourselves; free at our scale (Lite/Essentials free allowance, ~10k MAU) | social login, or a non-AWS deployment |
| D10 | Sign-in factor | phone + SMS code · email code · passkeys | **phone SMS (primary), email as an option** | many users lack regular email. Cost: ~$0.01 per SMS plus US sender registration (toll-free/10DLC). Risk of SMS pumping → WAF on the user pool, US numbers only, SNS spend limit | fraud observed or SMS costs grow |
| D11 | Network | NAT gateway · VPC endpoints · no VPC | **no VPC (v1)** → **endpoints + one NAT for external APIs (v2)** | NAT ≈ $33/month per AZ + $0.045/GB. With no RDS, v1 Lambda needs no VPC at all | v2 |
| D12 | Front door | API Gateway · ALB · Lambda function URL | **function URL behind CloudFront (v1)** → **private ALB via CloudFront VPC origin (v2)** | function URLs support streaming and cost $0. API Gateway HTTP APIs cap at 30 s and REST APIs at 29 s by default. A private ALB means only CloudFront can reach origin | — |
| D13 | Rate limiting | WAF only · app only · layered | **layered** (section 7) | IP-only limits block shared IPs (shelters, libraries); app limits alone don't stop floods at the edge | — |
| D14 | Spend protection | Budgets alerts · hard caps | **hard daily cap (500 turns) + per-turn token limits + spend circuit breaker** | Budgets only alerts. The cap bounds Bedrock at ≈ $1.55/day even under abuse | when the cap is raised |
| D15 | Packaging | Lambda zip · container image | **one container image for both** (Lambda Web Adapter) | the same image runs on Lambda (v1) and ECS (v2); the move is a deploy target change | — |
| D16 | Python stack | sync + threads · asyncio | **asyncio (FastAPI)**; Bedrock calls via a bounded executor | parallel model calls (5 intake, up to 15 receivers) and SSE fit asyncio; one ECS process can carry hundreds of waiting turns | — |
| D17 | Field encryption | at-rest only · app-level KMS envelope | **app-level KMS for health fields** + default at-rest encryption | a leaked export or a wrong read path never shows health details in plain text; ~$1/month | — |
| D18 | Logging | full transcripts · metrics-only | **metrics-only + structured events without free text** | privacy by design; debugging relies on stage timings, IDs and counts. Opt-in redacted sampling for evaluation only | — |
​
---
​
## 4. Architecture
​
### 4.1 v1 (launch)
​
```
Browser / PWA ──► CloudFront ──► S3 (static app)
     │              │  WAF: managed rules + rate limits (IP + session cookie)
     │              └──► Lambda function URL (OAC; only CloudFront may invoke)
     │                       FastAPI app via Lambda Web Adapter (response streaming)
     │                       ├─ verify Cognito JWT (optional; guests allowed)
     │                       ├─ limits: daily cap, per-session, reserved concurrency
     │                       ├─ assistant core  ──► Bedrock (IAM role, SigV4)
     │                       ├─ sites: in-memory index loaded from S3 (versioned file)
     │                       └─ DynamoDB: sessions (TTL), users, plans, counters ; KMS for health fields
     └──► Cognito user pool (phone/email codes) — WAF attached; Lambda triggers (pre-sign-up, post-confirmation)
​
S3 raw-data/ ──(S3 event)──► converter Lambda ──► S3 sites/v<N>.json.gz  (+ "current" pointer)
```
​
### 4.2 v2 (nationwide)
​
```
Browser ──► CloudFront + WAF ──(VPC origin)──► private ALB ──► ECS Fargate service (same image, uvicorn)
                                                        ├─ Bedrock (VPC endpoint)
                                                        ├─ RDS PostgreSQL + PostGIS (Multi-AZ, RDS Proxy optional): users, plans, sites
                                                        ├─ ElastiCache Redis: sessions (TTL), rate limits, candidate-set cache
                                                        └─ NAT (only for NWS / FoodData Central)
S3 raw ──► converter (Lambda or ECS task) ──► loader ──► PostGIS            Provider CMS (Phase 3) ──► PostGIS
```
​
What changes between v1 and v2: the deploy target, the adapters selected by environment variables, the network,
and a one-time data migration. **The core, the API routes and the frontend do not change.**
​
---
​
## 5. Code structure (ports and adapters)
​
```
backend/
  foodpath/
    core/                    # pure domain logic: no boto3, no SQL, no HTTP
      models.py              # dataclasses: Turn, Need, Candidate, Plan, Question, Site, SearchProgram, SessionState
      engine/
        intake.py            # prompt + parse + canonicalize (5 draws in parallel through LLMPort)
        grounding.py         # "only what the person said" checks (port of the repo's check_intake_packet)
        receivers.py         # access / schedule / logistics + hard-constraint validation
        joint.py             # product of candidates, weights, obligations (OMEGA_MAX)
        controller.py        # value of information, 2-step lookahead, costs (pure functions)
        planner.py           # need -> SearchProgram (deterministic)
        retriever.py         # pick one site per need
        repair.py            # relaxation diagnosis + repair questions
        knowledge.py         # Q&A with sources
      turn.py                # handle_turn(state, message, deps) -> (new_state, events, response)
      config.py              # EngineConfig: samples per role, receivers_sampled, K, OMEGA, costs, priors
    ports/                   # typing.Protocol interfaces (section 5.1)
    adapters/
      llm_bedrock.py   llm_fake.py
      sites_memory.py  sites_postgis.py
      sessions_dynamodb.py   sessions_postgres.py   sessions_redis.py
      users_dynamodb.py      users_postgres.py
      plans_dynamodb.py      plans_postgres.py
      quota_dynamodb.py      quota_redis.py
      crypto_kms.py          crypto_local.py (tests only)
      auth_cognito.py
      metrics_cloudwatch.py  metrics_stdout.py
    app/
      api.py                 # FastAPI: /turn (SSE), /sites, /me, /plans, /account, /health
      container.py           # builds adapters from environment (the only place that knows v1 vs v2)
      limits.py              # session + global limits, budget circuit breaker
    ingestion/
      convert.py             # raw -> normalized sites (shared by v1 and v2)
      load_postgis.py        # v2 only
  infra/                     # CDK: EdgeStack, AuthStack, DataV1Stack, ComputeLambdaStack | NetworkStack, DataV2Stack, ComputeEcsStack
  tests/
    core/                    # engine tests with llm_fake (fast, deterministic)
    contract/                # one suite per port, run against every adapter (section 10)
    eval/                    # wrapper around the research benchmark harness
    load/                    # k6/Locust burst tests
  Dockerfile                 # one image: uvicorn entrypoint + Lambda Web Adapter layer
```
​
**Rules that keep v2 cheap to reach:**
1. `core/` never imports from `adapters/` or any cloud SDK; it receives ports as arguments. A lint rule
   (import-linter) enforces this.
2. All storage access goes through repository ports with **domain objects** in and out. No DynamoDB item shapes
   or SQL rows leak into the core.
3. IDs are stable across stores: user ID = Cognito `sub`; plan ID = ULID; session ID = random 128-bit value.
4. Every write that can race uses **optimistic concurrency** (a `version` field), the same in both stores.
5. Time, randomness and configuration are injected (Clock, seed, EngineConfig), so tests and evaluations repeat.
​
### 5.1 Ports (interfaces)
​
```python
# foodpath/ports/__init__.py
from typing import Protocol, Sequence, AsyncIterator
from foodpath.core.models import *
​
class LLMPort(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResult: ...            # one call; retries/backoff inside
    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]:    # 1 greedy + n sampled, in parallel
        ...
​
class SiteRepository(Protocol):
    def search(self, program: SearchProgram, limit: int = 10) -> list[Site]: ...
    def vocabulary(self) -> Vocabulary: ...        # categories, counties, cities — used by grounding/receivers
    def version(self) -> str: ...                  # data version, recorded in each plan for provenance
​
class SessionStore(Protocol):
    async def load(self, session_id: str) -> SessionState | None: ...
    async def save(self, state: SessionState, expected_version: int) -> None: ...   # raises Conflict
    async def acquire_turn(self, session_id: str, ttl_s: int) -> bool: ...          # one turn in flight
    async def release_turn(self, session_id: str) -> None: ...
​
class UserRepository(Protocol):
    async def get_profile(self, user_id: str) -> Profile | None: ...
    async def put_profile(self, profile: Profile, expected_version: int | None) -> None: ...
    async def delete_user_data(self, user_id: str) -> None: ...     # profiles, plans, everything keyed by user
​
class PlanRepository(Protocol):
    async def list(self, user_id: str, limit: int = 20) -> list[SavedPlan]: ...
    async def put(self, user_id: str, plan: SavedPlan) -> None: ...
    async def delete(self, user_id: str, plan_id: str) -> None: ...
​
class QuotaCounter(Protocol):
    async def try_consume(self, key: str, limit: int, window: Window) -> bool: ...  # atomic, e.g. day cap, per session/min
​
class FieldEncryptor(Protocol):
    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> bytes: ...     # context binds to user_id + field
    def decrypt(self, blob: bytes, context: dict[str, str]) -> bytes: ...
​
class Metrics(Protocol):
    def stage(self, name: str, seconds: float, **dims) -> None: ...
    def model_call(self, role: str, seconds: float, tokens_in: int, tokens_out: int, ok: bool) -> None: ...
```
​
### 5.2 The turn handler: the core's single entry point
​
```python
# foodpath/core/turn.py
async def handle_turn(state: SessionState, message: str, deps: TurnDeps, cfg: EngineConfig
                      ) -> AsyncIterator[TurnEvent]:
    """Pure orchestration of one cycle (inverted from the research loop):
       intake -> grounding -> receivers (cached by input slice) -> joint -> controller
       -> ask | knowledge answer | commit (search -> repair | retriever).
    Yields StatusEvent(...) during work and exactly one final event:
       QuestionEvent | AnswerEvent | PlanEvent | ErrorEvent, plus the new SessionState.
    No I/O except through deps (LLMPort, SiteRepository, Metrics)."""
```
​
- `SessionState` holds everything the research loop kept in memory: messages, asked counts and question IDs,
  items used, turns used, receiver cache keys and results, repair rounds, fallback note, latest plan, record version.
- The receiver cache stores **normalized receiver outputs** keyed by a hash of the input slice, as in the repo's
  `projection_key`. Unchanged receivers are skipped on the next turn (11 calls instead of 21 in the demo).
- Parallelism: `deps.llm.sample()` runs 1 + n calls together. Receivers are submitted together (up to 15 calls).
  A per-process semaphore bounds total in-flight model calls (sized to the Bedrock quota).
​
### 5.3 The API layer (identical on Lambda and ECS)
​
```python
# foodpath/app/api.py
@app.post("/api/turn")
async def turn(req: TurnRequest, user: User | None = Depends(optional_user)):
    sid = req.session_id or new_session_id()
    if not await deps.quota.try_consume(f"day:{today()}", cfg.daily_cap, Window.DAY):
        raise HTTPException(429, "FoodPath is at capacity today.")
    if not await deps.quota.try_consume(f"sess:{sid}", 10, Window.MINUTE) or not await deps.sessions.acquire_turn(sid, 60):
        raise HTTPException(429, "Please wait for the current reply.")
    async def stream():
        try:
            state = await deps.sessions.load(sid) or SessionState.new(sid, user)
            async for ev in handle_turn(state, req.text, deps, cfg):
                if isinstance(ev, StateEvent):
                    await deps.sessions.save(ev.state, expected_version=state.version)
                else:
                    yield sse(ev)                       # status events keep CloudFront/ALB connections alive
        finally:
            await deps.sessions.release_turn(sid)
    return StreamingResponse(stream(), media_type="text/event-stream")
```
​
- `optional_user` verifies the Cognito access token with a maintained JWT library: signature against the cached
  JWKS, `iss`, `client_id`, `token_use == "access"`, `exp`. No token means guest; an invalid token means 401.
- Authorization: user-owned resources are always addressed by the `sub` from the token, never by an ID in the
  request.
- The response schema matches the frontend's adapter (`src/api/types.ts`), so the PWA switches from mock to live
  with `VITE_API_MODE=live`.
​
### 5.4 Adapter selection
​
```python
# foodpath/app/container.py  (the only module that knows about v1 vs v2)
def build_deps(env=os.environ) -> TurnDeps:
    llm      = BedrockLLM(model_id=env["MODEL_ID"], region=env["AWS_REGION"], max_inflight=int(env.get("LLM_MAX_INFLIGHT", 64)))
    sites    = {"memory": MemorySites.from_s3, "postgis": PostgisSites.from_dsn}[env["SITE_REPO"]](env)
    sessions = {"dynamodb": DynamoSessions, "postgres": PgSessions, "redis": RedisSessions}[env["SESSION_STORE"]](env)
    users    = {"dynamodb": DynamoUsers, "postgres": PgUsers}[env["USER_STORE"]](env)
    plans    = {"dynamodb": DynamoPlans, "postgres": PgPlans}[env["USER_STORE"]](env)
    quota    = {"dynamodb": DynamoQuota, "redis": RedisQuota}[env["QUOTA_STORE"]](env)
    return TurnDeps(llm, sites, sessions, users, plans, quota, KmsEncryptor(env["KMS_KEY_ID"]), CloudWatchMetrics())
```
​
| Env var | v1 | v2 |
|---|---|---|
| `SITE_REPO` | `memory` (`SITES_S3_URI`) | `postgis` (`DATABASE_URL` from Secrets Manager) |
| `SESSION_STORE` | `dynamodb` (`TABLE_NAME`) | `redis` at the 2a target (`postgres` is fine below ~200 writes/s) |
| `USER_STORE` | `dynamodb` | `postgres` |
| `QUOTA_STORE` | `dynamodb` | `redis` (`REDIS_URL`) |
| `MODEL_ID`, `ENGINE_*` | same | same |
​
### 5.5 One image, two runtimes
​
```dockerfile
FROM public.ecr.aws/docker/library/python:3.12-slim
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.0 /lambda-adapter /opt/extensions/lambda-adapter
ENV AWS_LWA_INVOKE_MODE=response_stream PORT=8080
WORKDIR /app
COPY backend/ ./
RUN pip install --no-cache-dir -r requirements.txt
CMD ["uvicorn", "foodpath.app.api:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
```
​
- On **Lambda**: the adapter extension proxies invocations to uvicorn, with response streaming through the
  function URL. Inside Lambda, binding to 0.0.0.0 is only the sandbox's local port; the function URL is the only
  way in, and its auth (OAC) limits it to CloudFront.
- On **ECS**: the same command; the ALB target group points at port 8080 in private subnets.
- Keep cold starts short: no `transformers`, lazy imports, and the site index loaded once per instance (v1).
​
---
​
## 6. Data design
​
### 6.1 v1: DynamoDB single table (on-demand, PITR on, TTL on `expires_at`)
​
| PK | SK | Item | Access |
|---|---|---|---|
| `SESSION#<sid>` | `STATE` | serialized `SessionState`, `version`, `lock_until`, `expires_at` (+24 h) | load/save per turn; conditional on `version` |
| `USER#<sub>` | `PROFILE` | language, consents, prefs (`health_enc`), `version` | `/me` |
| `USER#<sub>` | `PLAN#<ulid>` | saved plan JSON (health fields encrypted), `site_data_version` | `/plans` query by PK |
| `QUOTA#day#<yyyy-mm-dd>` | `COUNT` | `n` | `UpdateItem ADD n 1` with condition `n < :cap` |
| `QUOTA#sess#<sid>#<minute>` | `COUNT` | `n`, `expires_at` | per-session rate |
​
### 6.2 v2: PostgreSQL + PostGIS
​
```sql
create table users      (user_id text primary key, created_at timestamptz not null default now(), version int not null default 0);
create table profiles   (user_id text primary key references users on delete cascade, language text,
                         consents jsonb not null, prefs jsonb not null, health_enc bytea, version int not null default 0);
create table plans      (plan_id text primary key, user_id text not null references users on delete cascade,
                         created_at timestamptz not null, plan jsonb not null, health_enc bytea, site_data_version text);
create index on plans (user_id, created_at desc);
create table sessions   (session_id text primary key, state jsonb not null, version int not null,
                         lock_until timestamptz, expires_at timestamptz not null);   -- purge job deletes expired rows
create table organizations (org_id text primary key, name text not null);           -- Phase 3 provider CMS
create table sites      (site_id text primary key, org_id text references organizations, name text not null,
                         categories text[] not null, county text, city text, zipcode text,
                         geom geography(Point, 4326), intake_methods text[], document_requirements text[],
                         eligibility text[], source text, updated_at timestamptz, data_version text);
create table site_hours (site_id text references sites on delete cascade, day smallint, open_min smallint, close_min smallint);
create index on sites using gist (geom);
create index on sites using gin (categories);
create index on sites (county);
```
​
- The same domain objects map to both stores. `SessionState` and `Plan` are stored as one JSON document in both
  (DynamoDB item / `jsonb` column), so migrating is a copy, not a transform.
- Optimistic concurrency: DynamoDB `ConditionExpression version = :v`; Postgres
  `update … set version = version + 1 where … and version = $v`.
- **Two-stage site search (v2):** one PostGIS query per turn fetches candidates for the turn's categories within
  the region or radius (`categories && $1 and ST_DWithin(geom, $point, $radius)`, or `county = any($2)`); the
  engine then filters every interpretation in memory, so searches per turn stay at 1 instead of ~32.
- **Sessions at v2 scale** live in Redis (`SET sess:<id> <json> EX 86400`, version checked in a Lua script or
  `WATCH`); the `sessions` table above is used only below ~200 writes/s.
- Daily cap in Postgres or Redis: `INCR` + `EXPIRE` in Redis; or
  `insert … on conflict do update set n = n + 1 where n < cap returning n`.
​
### 6.3 Site data pipeline (shared)
​
1. A raw file lands in `s3://…/raw/` (211 export, provider sheet).
2. The converter (`ingestion/convert.py`) normalizes it to the canonical schema: categories, counties, cities,
   ZIPs, schedule windows, intake methods, document requirements, eligibility tags, source, updated date. It
   rejects rows that fail validation and writes `sites/v<N>.json.gz` plus a manifest. A "current" pointer moves
   only after validation passes.
3. v1: each Lambda instance loads the current version on cold start and re-checks the pointer every few minutes.
4. v2: `load_postgis.py` upserts the same file into `sites`/`site_hours` in a transaction and records
   `data_version`.
5. Each plan records the `site_data_version` it used, which supports the "source + last-updated date" promise.
​
---
​
## 7. Security, abuse and spend controls
​
| Layer | v1 | v2 |
|---|---|---|
| Edge | WAF on CloudFront: AWS managed core rules, known bad inputs, IP reputation; body size limits; rate rule on `/api/turn` keyed by IP **and** session cookie | same |
| Origin lock | function URL with CloudFront origin access control | private ALB via CloudFront VPC origin; security groups allow only the necessary paths |
| Auth endpoints | WAF on the Cognito user pool; US-only phone numbers (pre-sign-up trigger); SNS SMS spend limit | same |
| Daily cap | DynamoDB conditional counter (500) | Redis/Postgres counter |
| Session limits | one turn in flight, ≤ 10/min, ≤ 8 agent turns per conversation | same |
| Global concurrency | Lambda reserved concurrency (e.g. 100–200) + per-process model semaphore | ECS task count × per-task cap; return 503 "busy" when saturated |
| Bedrock | IAM role allowed `bedrock:InvokeModel` on the chosen model ARN only; quota checked against the burst (50 turns/s ≈ 900 calls/s) | same, plus VPC endpoint |
| Spend | per-call `maxTokens`; daily spend counter → "economy mode" (fewer samples) → pause; AWS Budgets alerts | same |
| Data | KMS envelope encryption for health fields (encryption context = user ID + field); TTL on sessions; `DELETE /account` removes Cognito user + all `USER#` data | same (cascade deletes) |
| Logs | metrics-only (stage timings, counts, IDs); no message text or health values; 30-day retention | same |
| Secrets | none in v1 (IAM roles) | DB credentials in Secrets Manager with rotation |
​
---
​
## 8. Cost model
​
### 8.1 v1 at the 500 turns/day cap (≈ 15k turns/month)
​
| Item | ≈ $/month |
|---|---|
| Bedrock (15k × $0.0031) | 46 |
| Lambda (≈ 29k GB-s; likely within the free tier) | 0–1 |
| CloudFront, S3 | 1–3 |
| WAF (web ACL + ~4 rules + requests) | 9 |
| DynamoDB on-demand, KMS key | 1–2 |
| Cognito (free allowance) + SMS codes | 0–5 |
| CloudWatch, Route 53 | 2–3 |
| **Total** | **≈ 60–70** |
​
Worst case under abuse is bounded by the cap: ≈ $1.55/day of model spend.
​
### 8.2 v2 sizing guide (nationwide)
​
| Item | Sizing rule | ≈ $/month (illustrative) |
|---|---|---|
| ECS Fargate ARM | ~50 ms CPU per turn: 1 vCPU ≈ 12 TPS at 60% utilization → 18 vCPU at the 200 TPS burst for 3 meal hours, ~4 vCPU otherwise; extra peak tasks on Fargate Spot | 120–200 |
| ALB | ~$18 + LCUs | 20–30 |
| RDS PostgreSQL + PostGIS (Multi-AZ) | ≈ 1M sites + 200k users: r7g.large class + storage; read replica for search at peak; RDS Proxy if connections spike | 250–600 |
| ElastiCache Redis (primary + replica) | sessions, rate limits, candidate-set cache | 60–200 |
| Cognito | ≈ 200k signed-in MAU beyond the free allowance (Lite ≈ $0.0055/MAU, Essentials ≈ $0.015/MAU; check current pricing) | 1,000–2,900 |
| VPC endpoints (Bedrock, ECR, Logs, S3, Secrets) + 1 NAT | | 40–80 |
| **Bedrock** | turns × $/turn (≈ $0.0031 today) | **dominant**: ≈ 15.8M turns ≈ $49k (≈ $20–25k with the levers below) |
​
**Model cost levers** (all are `EngineConfig` flags; adopt only after checking accuracy, section 10):
- greedy-only receivers: −40–45% tokens;
- intake samples 4 → 2: −15–18%;
- skip sampling when the message states no values;
- cheaper model per role;
- prompt caching where Bedrock supports it for the chosen model.
​
---
​
## 9. Migration plan: v1 → v2
​
### 9.1 When to start
Start when **any** of these is true. Plan about 8–10 weeks ahead of the expected date.
​
| Trigger | Signal (dashboard) |
|---|---|
| Cost break-even | sustained > ~1.8M turns/month, or Lambda duration > ~$50/month and rising |
| Data | multi-state rollout, > ~100k sites, or radius search needed |
| Provider CMS (Phase 3) | providers editing hours/closures (relational, transactional edits) |
| Latency/limits | Lambda concurrency or cold starts affecting p95 at sustained peaks |
​
### 9.2 Phases
​
| Phase | Weeks | What | Exit gate (must pass to continue) | Rollback |
|---|---|---|---|---|
| **0. Readiness** (during v1) | ongoing | keep the core free of AWS imports; contract tests for every port; metrics per stage; record anonymized search programs for replay; **request Bedrock quotas for the v2 target** | contract suites green for v1 adapters; quota requests approved or alternatives decided | — |
| **1. Build v2 infrastructure** | 1–2 | CDK: NetworkStack (VPC, private subnets, endpoints, 1 NAT), DataV2Stack (RDS PostgreSQL + PostGIS Multi-AZ, Redis, Secrets Manager with rotation), ComputeEcsStack (ECS service from the **same image**, private ALB, CloudFront VPC origin on a **staging** distribution). Least-privilege task role | staging reachable only via CloudFront; anonymous user endpoints → 401; origin not publicly reachable | delete the staging stacks (no production impact) |
| **2. Site data in PostGIS** | 2–3 | run `load_postgis.py` on the current sites file; implement the two-stage search; onboard additional states through the same converter | **search parity**: replayed programs return identical site lists in `MemorySites` and `PostgisSites`; the converter rejects invalid rows | keep v1 on the S3 file (unchanged) |
| **3. Shadow testing** | 3–4 | send a sample of production traffic to v2 *without returning its answers*: (a) replay recorded search programs and session loads/saves (no model cost); (b) mirror ≤ 5% of live `/turn` in a short window to compare outcomes and latency (doubles model cost for that slice) | v2 p95 ≤ v1 p95 + 10%; outcome agreement on replays; no errors | turn shadowing off |
| **4. User and plan migration** | 4–5 | (1) enable **dual-write** (`CompositeRepository` writes DynamoDB + Postgres, reads DynamoDB); (2) backfill: DynamoDB export → transform keys → load Postgres; (3) verify counts and per-user checksums; (4) switch **reads** to Postgres (still dual-writing); (5) after 7 days with no mismatches, stop writing DynamoDB | zero checksum mismatches over 7 days; `DELETE /account` removes data in both stores | switch reads back to DynamoDB (it was written throughout) |
| **5. Traffic cutover** | 5–6 | CloudFront continuous deployment (weighted staging distribution with **session stickiness**, so a conversation stays on one side): 5% → 15% → promote to 100%. Sessions are not migrated; in-progress v1 conversations finish on v1 or expire (24 h TTL) | at each step: error rate ≤ v1, p95 within target, cost per turn within ±10%, evaluation accuracy unchanged | set the weight to 0% or keep/restore the previous distribution configuration |
| **6. Scale up** | 6–8 | raise limits in steps (e.g. 5k → 50k → 500k turns/day): Bedrock quota, ECS scaling (scheduled + target tracking, Spot for burst tasks), Redis sizing, RDS instance class and read replica, two-stage search caching | load test at each step reaches its TPS target with p95 ≤ 15 s and < 0.5% throttles | lower the limits again; scale back |
| **7. Decommission v1 paths** | 8+ | remove the Lambda origin from the distribution after ≥ 2 stable weeks; export the DynamoDB table to S3; delete the table only after the retention period **and an explicit approval** (production data); keep the Lambda image tag for emergency fallback for 30 days | no reads/writes on v1 resources for 14 days | re-attach the Lambda origin (until the table is deleted) |
​
### 9.3 What stays the same
- **Cognito** user pool and user IDs (`sub`): accounts and tokens keep working with no user action.
- **API contract** and the frontend: no client release is needed.
- **Core engine and prompts:** the same image runs on both sides, so answer quality changes only if
  `ENGINE_*`/`MODEL_ID` change, which they must not during the migration.
​
### 9.4 Risks and mitigations
​
| Risk | Mitigation |
|---|---|
| Bedrock quota not ready for v2 traffic | Phase 0 request; greedy-only receivers; concurrency caps queue bursts; staged limits (phase 6) |
| Search differences (PostGIS vs memory) change answers | parity gate on replayed programs (phase 2); shadow comparison (phase 3) |
| Data loss or drift during user migration | dual-write + checksums + read switch with instant rollback; DynamoDB kept until approved deletion |
| A conversation split between v1 and v2 mid-way | CloudFront session stickiness; sessions not migrated (24 h TTL) |
| RDS connection storms at burst | small connection pools per task; RDS Proxy if needed; Redis for the hot session path |
| Cost jump from always-on infrastructure | cut over only past the break-even; Spot for burst tasks; scheduled scale-down off-peak |
| NAT and data-processing charges | VPC endpoints for Bedrock, ECR, Logs, S3, Secrets; NAT only for external APIs |
​
---
​
## 10. Testing and evaluation
​
| Suite | What it proves | Runs |
|---|---|---|
| `tests/core` | engine behaviour with `llm_fake`: grounding rules, clustering, controller values (e.g. the ask-order example in the controller notes), repair | every commit |
| `tests/contract` | each port behaves the same on every adapter: search parity (memory vs PostGIS), optimistic-concurrency conflicts, quota atomicity under concurrency, cascade delete | every commit (Docker DynamoDB Local / Postgres) |
| `tests/eval` | accuracy and question count on the research benchmark (HoosierHelp) for each model/sampling change; reports accuracy per dollar | before changing `MODEL_ID` or `ENGINE_*` |
| `tests/load` | the 50 turns/s burst: p50/p95 latency, throttles, cap behaviour, cost per turn | before launch and each infra change |
| Security checks | anonymous calls to user endpoints → 401; user A cannot read B's plans; origin unreachable except via CloudFront; account deletion leaves no data | pre-release |
​
---
​
## 11. Observability
​
- Per turn: total latency; per-stage latency (intake, receivers, controller, wording, retriever); model calls,
  tokens and estimated cost by role; receiver cache hits; outcome type. Emitted as CloudWatch EMF metrics, as in
  `demo/turn_demo.py`'s summary.
- Alarms: p95 latency, Bedrock throttles/errors, 429 rate, daily-cap hits, spend over threshold, ingestion failures.
- Each turn's trace ID is returned to the client (and shown in the Inspector) for support, without logging
  content.
​
---
​
## 12. Known issues to address before launch
​
From the 2026-10-28 Bedrock run:
1. **Invented eligibility value.** Port the repo's document/eligibility grounding (values must appear in the
   person's replies, `workflow.py:1050-1057`). The demo's simplified grounding let a greedy draw add `low_income`,
   which suppressed a question.
2. **Question wording suggested options**, against the prompt, and confused intake method with delivery method.
   Tighten the wording prompt and validate the output (no option lists; must mention the target field).
3. **Invalid draws** (2/5 intake draws in one turn). Measure the parse-failure rate per model; consider structured
   output or one repair retry.
4. **Receivers over-flag obligations** on known fields with this model. Tune the receiver prompts; code-level
   validation already prevents value changes.
5. **Latency distribution:** run ≥ 10 conversations (and the load test) for p50/p95, not a single run.
​
---
​
## 13. Open questions
​
| # | Question | Owner | Default |
|---|---|---|---|
| 1 | Does the 500/day cap count `/turn` requests or conversations? | product | `/turn` requests |
| 2 | Phone-only sign-in, or email as well? | product | phone primary, email optional |
| 3 | Can the Indiana 211 snapshot be used in a public deployment (license/terms)? | data owner | not until confirmed; fictional data for demos |
| 4 | Bedrock quotas for the chosen model in the chosen region (RPM/TPM) | infra | request an increase sized to the burst |
| 5 | Which region (Qwen3 availability, latency to users)? | infra | us-west-2 |
| 6 | Retention of saved plans and profiles | privacy | until the user deletes; sessions 24 h |
