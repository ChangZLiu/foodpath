`npm run gen:api` writes `schema.d.ts` here from the backend's `/openapi.json` (needs `ENABLE_DOCS=1` on the backend).
The SSE events of `POST /api/turn` are not in the OpenAPI document; `src/api/live.ts` documents them.
