# FoodPath frontend

Mobile-first web app for FoodPath, built from `../design.md` (behaviour) and `../index.html` (visuals). It runs on in-page mock
data or against the real backend in `../backend`, and is the same code the iOS and Android apps will wrap.

```bash
npm install
npm run dev        # http://127.0.0.1:5173 with mock data (demo params: ?fast=1&now=2026-10-15T10:30&scenario=A)
npm test           # unit and flow tests
npm run e2e        # Playwright + axe (first run: npx playwright install chromium)
```

## Running against the backend

```bash
cd ../backend && .venv/bin/python -m foodpath.app.local   # http://127.0.0.1:8080
cd ../frontend && npm run dev:live                        # sign in with a user from backend/local.env
```

`.env.live` turns on live mode and the Vite dev server proxies `/api` to the backend, so no CORS setup is needed. To use another
port, set `VITE_PROXY_TARGET`. All variables are listed in `.env.example`.

Deployed backends sign in through Cognito: set `VITE_AUTH_MODE=cognito`, `VITE_COGNITO_REGION` and `VITE_COGNITO_CLIENT_ID`.

## How live mode maps to the backend

`src/api/live.ts` is the whole contract with the server. Pages and state only see the model in `src/api/types.ts`.

| The app expects (design.md) | The backend has | What `live.ts` does |
|---|---|---|
| Opaque `record` | `session_id` | Carries `session_id` in `record` |
| Option, skip, correction, feedback turns | One `text` field | Sends plain text; Skip sends "No preference" |
| Question options | Free-text questions only | Options are empty, so the person types; there is no pencil to change an answer |
| One site, meal advice, travel times | One site per need, no advice or travel | First site is Go, others are "Also in your plan"; those sections are left out |
| Checks from the backend | None | Worked out from the site: not open today, no hours listed, may only serve certain people, need with no match |
| Revised plans with `changes` | A fresh search | "What changed" comes from comparing with the previous plan |
| `GET /api/sites?lat&lng&when&type` | Filters by category, county, day, time; no distance | Filters translated; no coordinates means no map, just the list |

Two different outcomes when there is no plan:

- **No plan came back** (error, timeout, empty response): the plan card and Plan tab go grey, with Try again and Start over. A previous plan stays readable, marked as not updated. The `unresolved` error hides Try again, because the same words would fail again.
- **The search found nothing** (`plan` event with no site for any need): the backend's `message` and notes are shown instead of a plan, with Start over. Any earlier plan is dropped, matching the server. If only some needs matched, it's still a plan, and the unmatched need is listed as a check.

Try them in mock mode with `?fail=once` and `?fail=noplan`.

Known gaps, all on the backend side:

- **Replanning can't exclude a place.** "It's closed" is sent as text, but the engine has no way to rule a site out, so it can return the
  same place. The app then says so instead of pretending the plan changed.
- **No knowledge answers yet.** The "What does low sodium mean?" quick start is hidden in live mode. The app already handles `answer` events.
- **No `locale`.** Spanish translates the interface, but backend questions and messages stay in English.
- **Demo sites have no coordinates** and are fictional (Maple County, not Indianapolis).
- **Not used yet:** `/api/me`, `/api/plans`, `/api/history` and `DELETE /api/account` have no screens in the design.

## Mobile apps

The iOS app is this build inside [Capacitor](https://capacitorjs.com) 8 (`ios/`, kept in the repo: it holds the
permission texts in `ios/App/App/Info.plist`, the app icon and the launch screen). Capacitor 8 and App Store uploads both need
**Xcode 26** (macOS 15.6 or later).

```bash
npm run build:ios      # web build with .env.ios (API https://d3h00dzj1rxf60.cloudfront.net) + cap sync ios
npm run ios            # the same, then opens Xcode: pick a simulator or device and Run; Product > Archive to upload
```

`.env.ios` repeats the Cognito client id from `.env.aws`: when `backend/infra/scripts/deploy.sh` changes that one, copy it over.
Bump the version in Xcode (General > Identity: Version, Build) for every TestFlight upload; Build must always go up.

The Android app is the same build in `android/` (Capacitor 8, kept in the repo: permissions in
`android/app/src/main/AndroidManifest.xml`, icons and splash under `android/app/src/main/res`). It needs **JDK 21** and the
Android SDK (platform 36); `android/local.properties` names the SDK folder.

```bash
export JAVA_HOME=~/Library/Java/JavaVirtualMachines/jdk-21.0.13.1+2/Contents/Home ANDROID_HOME=~/Library/Android/sdk
npm run build:android  # web build with .env.ios (the native values are the same) + cap sync android
npm run apk            # the same, then signed release files:
                       #   android/app/build/outputs/apk/release/app-release.apk     (install on a phone)
                       #   android/app/build/outputs/bundle/release/app-release.aab  (upload to Google Play)
npm run android        # opens Android Studio instead
```

Release builds are signed with the upload key in `~/.config/foodpath/android/` (`foodpath-upload.jks` plus `keystore.properties`;
set `FOODPATH_KEYSTORE` to use another properties file). It is not in the repo: back it up. Raise `versionCode` in
`android/app/build.gradle` for every Play upload.

Native needs a little backend and project setup:

- **API URL:** `VITE_API_BASE_URL` must be an absolute https URL.
- **CORS:** the API allows `capacitor://localhost` (iOS) and `https://localhost` (Android) (`CORS_ORIGINS`, set by `backend/infra`).
- **Permissions:** iOS has location, camera and photo library texts in `Info.plist`; Android asks for location
  (`ACCESS_COARSE_LOCATION`, `ACCESS_FINE_LOCATION`). Meal photos use the system picker, which needs no permission.

What already makes the code compatible:

- Device APIs sit behind `src/platform/index.ts` (storage, share, print, location). Swap a function body for a Capacitor plugin as needed.
  Print is hidden in the native shell because WebViews ignore `window.print()`.
- Safe-area insets, `viewport-fit=cover` and `dvh` layout, 44 px touch targets, and no hover-only controls.
- Auth is a Bearer header, never cookies, so it works cross-origin from a WebView.
- SSE is read with `fetch` streams, which WebViews support. Keep the `CapacitorHttp` plugin disabled: it buffers responses and would
  hide progress. Without a streaming body the turn still completes, without status text.
- The service worker is skipped in the native shell.

Sign-in tokens live in session storage. For a real app release, move the token to the Keychain/Keystore and add Cognito refresh tokens,
so people don't have to sign in each time the app restarts.

## Layout

`src/api` client and backend mapping · `src/mocks` mock backend · `src/state` session and location · `src/platform` device APIs ·
`src/pages` and `src/components` UI · `src/locales` en and es · `e2e` Playwright · `deploy/nginx.conf` sample server config
