-- Meal history (core/meals): what the person said they ate, kept only with the meals consent.
-- The foods are KMS-envelope encrypted by the application (base64 text); the photo is never stored.
CREATE TABLE meals (
    entry_id   text PRIMARY KEY,                       -- ULID
    user_id    text NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    eaten_on   text NOT NULL,                          -- YYYY-MM-DD
    created_at timestamptz NOT NULL,
    source     text NOT NULL DEFAULT 'text',
    items_enc  text
);
CREATE INDEX meals_user ON meals (user_id, eaten_on DESC, entry_id DESC);
