# FoodPath pantry inventory CMS

Food pantry staff publish what food they have, once a day, so FoodPath can recommend food from what a pantry actually
has instead of from all 25 categories in `pantry_map.json`. Staff can type items in or photograph shelves, deliveries or
written lists. Claude (on Amazon Bedrock in your AWS account) reads each photo into suggested items in FoodPath's own
food categories. Staff review the suggestions and then publish.

| Piece | Where |
|---|---|
| Web app (this folder) | React + Vite + Tailwind, served at `<FoodPath-Api.Url>/cms/` from the same CloudFront distribution |
| API | `backend/foodpath/cms/` → `/api/cms/*`, mounted into the existing FoodPath API Lambda (`CMS=aws`) |
| Data | DynamoDB table `Inventory` (pantries, staff assignments, one list per pantry per day), S3 bucket `PantryPhotos` (expires after 30 days) |
| Photo reader | Claude Opus 5.5 via Claude in Amazon Bedrock (`anthropic.claude-opus-5-5`), JSON-schema output, refusal fallback to Opus 4.8 |
| Output for FoodPath | `s3://<SitesBucket>/inventory/current.json`, rewritten on every publish |
| Sign-in | Its own Cognito pool, separate from FoodPath's. Accounts only from invite links |

## Daily flow (staff)

1. Sign in. Someone with one pantry lands straight on its list for today.
2. If today has no list yet, the editor starts from the most recent one, so a daily update is: untick what ran out,
   tick what came in, publish.
3. **What do you have today?** is a checklist of FoodPath's foods, the 25 in `pantry_map.json` that the food guide
   recommends (Canned beans, Oatmeal, Peanut butter…). Ticking one adds it; quantity and details ("black beans, low
   sodium") are optional. Each food is on a list once, under its own name.
4. **Other items** is free text for anything not on that list (baby formula, diapers). A typed food that is on the
   list ("pinto beans") ticks that food instead, with the text kept as its details.
5. **Take or choose photos** (up to 10 at a time). Each photo is shrunk in the browser (long edge 1568 px), uploaded
   straight to S3, then read. Suggestions show which food each thing is; staff untick or correct them, and adding them
   ticks those foods. Then **Publish**.

## Admin flow

CMS admins see **Food pantries**: every FoodPath food site (search, plus state, city and ZIP filters), which ones are
set up in the CMS, and who hasn't updated today. **Set up** turns a site into a CMS pantry linked to it; from its
panel the admin creates the owner's invite link.

## Accounts, roles and invite links

**Sign-in is the FoodPath app's page** (`/`, or the iOS app): tapping **"Sign in as a food provider"** (under "Forgot your password?") signs in with a CMS
account and opens `/cms/`. Signing out of the CMS, or opening it signed out, goes back there with that choice made
(`/?as=provider`). Invite links (`/cms/#/invite/...`) still open the CMS's own page for creating the account. Local runs
(`npm run dev`, no `VITE_SIGN_IN_URL`) keep the CMS's own sign-in page. The iOS app bundles this CMS (`frontend`
`npm run build:ios`, `.env.ios` here).

CMS accounts are still a **separate system from FoodPath accounts**: the CMS has its own Cognito user pool (`FoodPath-Auth`
outputs `CmsUserPoolId` / `CmsUserPoolClientId`). A FoodPath app account, even a FoodPath admin, cannot sign in here,
and a CMS account cannot sign in to the app. The same email may have one of each; they are unrelated.

| Role | Who | Can |
|---|---|---|
| Admin | the CMS pool's `admin` group (`scripts/create-cms-admin.sh`) | Every pantry: set FoodPath sites up, link sites, delete pantries, remove owners |
| Owner | invited per pantry | Their pantry only: edit the food list, rename it, invite staff and co-owners, remove staff |
| Staff | invited per pantry | Edit the food list |

**There is no sign-up and no add-by-email.** An account exists only once someone registers from an invite link.
An admin (or a pantry's owner) creates the link for a role and **an email address, which is required**, then
sends it (copy button or pre-filled email). The link opens a page titled "Create your account to manage
<pantry name>", showing the pantry's address, the role, and the email (read-only). The person chooses a password
and is signed in. If that email already has a CMS account (it runs another pantry), the page asks them to sign in
with it to add this pantry; a signed-in account with a different email is refused.

Links don't expire: each works once, until it is used or cancelled (or its pantry deleted), and only their SHA-256 is stored. The email counts as
verified because the invite named it, which is what makes "Forgot password" work.

## Run locally

```bash
cd backend && ../.venv312/bin/python -m foodpath.app.local          # local.env has CMS=memory, a fake photo reader
cd cms-frontend && npm install && npm run dev                         # http://127.0.0.1:5174/cms/
```

Sign in as `admin@example.org` / `foodpath-local-admin` (`CMS_ADMIN_*` in `backend/local.env`; local CMS accounts are
separate from the app's `LOCAL_USERS`). Set a pantry up, create an invite link, open it in a private window and register.

## Deploy

`backend/infra/scripts/deploy.sh` builds this app with the main one and deploys everything. The new context keys in
`cdk.json` are `cms`, `cmsFrontendDir`, `cmsModelId`, `cmsFallbackModelId` and `cmsPhotoRetentionDays`. Before the
first deploy:

* Enable **Claude Opus 5.5** (and Opus 4.8, the fallback) under Amazon Bedrock → Model access in your region.
* The API role gets `bedrock-mantle:CreateInference` on `*`. Narrow it to the model ARNs once you confirm their format
  in your account.
* Then run `scripts/create-cms-admin.sh you@example.com` (a CMS account, separate from any FoodPath account) and open
  the `CmsUrl` output.

## The export FoodPath reads

```json
{"version": "inv-20261115T140000Z", "generated_at": "...", "categories_version": "pantry-map-2026-11-08",
 "pantries": [{"pantry_id": "p_…", "site_id": "<FoodPath site id>", "name": "…", "date": "2026-11-15",
               "updated_at": "…", "note": "…", "categories": ["canned_beans", "oatmeal"],
               "items": [{"name": "Black beans", "category": "canned_beans", "quantity": "24 cans", "notes": "low sodium"}]}]}
```

`foodpath.cms.export.load_current(uri, max_age_days=2)` returns `{site_id: entry}` for linked pantries with a recent
list. Category ids are the `pantry_map.json` ids `build_guide` already uses. The next step is to have the guide keep only
the categories the site has in stock (and name the actual items), falling back to today's behavior when there is no
recent list. The API's read grant on `inventory/*` is already in place.
