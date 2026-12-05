"""Engine configuration. Defaults are the paper's App. G parameters; every model-cost lever in the design (section 8.2)
is a field here so it can be switched per deployment through ENGINE_* environment variables."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field


@dataclass(frozen=True)
class EngineConfig:
    s_draws_intake: int = 4            # G.2: one greedy + four random samples
    s_draws_receivers: int = 4         # 0 = greedy-only receivers (about -40-45% tokens; validate accuracy first)
    s_draws_retriever: int = 4
    k_max: int = 3                     # G.2: candidates kept per packet
    omega_max: int = 16                # G.2: joint interpretations retained
    voi_depth: int = 2                 # G.5
    c_item: float = 0.04               # G.6
    c_fallback: float = 0.06           # G.6
    p_fallback: float = 0.5            # G.5
    items_budget: int = 2              # disagreement/unknown questions the controller may spend
    q_max: int = 6                     # menu size
    t_fb: int = 5                      # turns the fallback path can need after the last ordinary question
    max_calls_step: int = 60           # G.7: model calls per turn; beyond it invocations degrade to greedy-only
    max_calls_episode: int = 180       # G.7: per conversation
    max_repair_rounds: int = 2         # G.7
    max_adjustments: int = 6           # G.4
    max_fallback_questions: int = 3    # G.4
    max_agent_turns: int = 8           # agent actions per conversation (questions + searches + final)
    result_limit: int = 10
    proposal_max_tokens: int = 512
    receiver_max_tokens: int = 1536
    temperature: float = 0.7
    top_p: float = 0.9
    # P(a need has a real constraint in a field) for the budgeted intake questions. The research estimated these from
    # the HoosierHelp training specs (rclup.workflow.HoosierWorkflow._group_priors); re-estimate on production data.
    field_priors: dict = field(default_factory=lambda: {"location": 0.5, "schedule": 0.5, "intake_methods": 0.5,
                                                        "available_documents": 0.5, "eligibility": 0.5})
    seed: int = 0
    # 1: answer buttons (chips) under the documents/situation, travel and cooking questions, as the app shows them;
    # 0: a plain chat, every question in words only and every answer typed (a text-only client; the evaluation's
    # chat-route tests, where answers must be read, not tapped)
    chips: int = 1

    def economy(self) -> "EngineConfig":
        """Spend circuit breaker, first stage: fewer samples everywhere."""
        return dataclasses.replace(self, s_draws_intake=min(self.s_draws_intake, 2), s_draws_receivers=0, s_draws_retriever=0)

    @classmethod
    def from_env(cls, env) -> "EngineConfig":
        """ENGINE_<FIELD>=value overrides (e.g. ENGINE_S_DRAWS_RECEIVERS=0)."""
        kw = {}
        for f in dataclasses.fields(cls):
            raw = env.get(f"ENGINE_{f.name.upper()}")
            if raw is None or f.name == "field_priors":
                continue
            kw[f.name] = type(getattr(cls(), f.name))(raw)
        return cls(**kw)
