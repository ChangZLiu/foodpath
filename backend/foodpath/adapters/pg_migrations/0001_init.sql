-- Users, profiles, saved plans and history (design 6.2 + the profile/history key design).
-- Health and location are KMS-envelope encrypted by the application and stored as base64 text.
CREATE TABLE users (
    user_id    text PRIMARY KEY,                       -- Cognito sub
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX users_created ON users (created_at DESC, user_id DESC);
CREATE TABLE profiles (
    user_id      text PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE,
    language     text NOT NULL DEFAULT 'en',
    consents     jsonb NOT NULL DEFAULT '{}',
    prefs        jsonb NOT NULL DEFAULT '{}',
    health_enc   text,
    location_enc text,
    version      integer NOT NULL
);
CREATE TABLE plans (
    plan_id           text PRIMARY KEY,               -- ULID
    user_id           text NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    created_at        timestamptz NOT NULL,
    title             text NOT NULL DEFAULT '',
    plan              jsonb NOT NULL,                  -- health values removed
    health_enc        text,
    site_data_version text NOT NULL DEFAULT ''
);
CREATE INDEX plans_user ON plans (user_id, plan_id DESC);
CREATE TABLE history (
    entry_id          text PRIMARY KEY,               -- ULID
    user_id           text NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    created_at        timestamptz NOT NULL,
    expires_at        timestamptz NOT NULL,
    needs             jsonb NOT NULL,
    site_ids          jsonb NOT NULL,
    outcome           text NOT NULL,
    filters           jsonb NOT NULL,                  -- health values removed; no conversation text
    health_enc        text,
    site_data_version text NOT NULL DEFAULT ''
);
CREATE INDEX history_user ON history (user_id, entry_id DESC);
CREATE INDEX history_expiry ON history (expires_at);
