# FoodPath: App Store submission materials

Copy each field into App Store Connect. Character limits are Apple's; every value below fits.
Things you must fill yourself are marked **[YOU]**.

---

## 1. App Information (left sidebar → General → App Information)

| Field | Value |
|---|---|
| Name (30) | `FoodPath: Free Food Finder` (if "FoodPath" alone is free, you can use just that) |
| Subtitle (30) | `Food pantries & free meals` |
| Bundle ID | `org.foodpath.app` |
| Primary language | English (U.S.) |
| Primary category | Lifestyle |
| Secondary category | Food & Drink |
| Content rights | "No, it does not contain, show, or access third-party content" is **wrong** here: the map shows OpenStreetMap tiles and the app shows pantry info. Choose **"Yes, … and I have the necessary rights"** (OSM is open-licensed and attributed on the map). |

### Age rating questionnaire (suggested answers)
- Violence, sexual content, profanity, horror, drugs/alcohol/tobacco, gambling, contests, mature themes: **None**
- Medical or treatment information: **Infrequent/Mild** (general food and nutrition info; the app says it is not medical advice)
- Unrestricted web access: **No**
- User-generated content shared with other users / messaging between users: **No** (the chat is with the app, not other people)
- Advertising: **No**
- Age assurance / parental controls: **No**

---

## 2. Pricing and Availability
- Price: **Free**
- Availability: **United States** only is the sensible choice (service area is Indiana). You can add more countries later.

---

## 3. App Privacy

- Privacy Policy URL: `https://d3h00dzj1rxf60.cloudfront.net/privacy.html`
- **Do you or your third-party partners use data for tracking?** → **No**

**Do you collect data from this app?** → **Yes**. Declare these (all purposes = **App Functionality** only; none used for tracking):

| Apple data type | What it is in FoodPath | Linked to user? |
|---|---|---|
| Contact Info → **Email Address** | Cognito account email | Yes |
| Contact Info → **Phone Number** | optional, if the user adds one | Yes |
| Health & Fitness → **Health** | saved health/situation details, meal history | Yes |
| Location → **Precise Location** | device location used as the starting point (sent to the server and Google Routes) | Yes |
| Location → **Coarse Location** | saved home area | Yes |
| User Content → **Photos or Videos** | meal photos (analysed then discarded); pantry shelf photos (kept up to 30 days) | Yes |
| User Content → **Other User Content** | chat messages, saved plans, plan history | Yes |
| Identifiers → **User ID** | Cognito user ID | Yes |

Do **not** declare: Usage Data, Diagnostics, Purchases, Financial Info, Browsing History, Contacts, Sensitive Info (unless you consider "situation details" sensitive — declaring it is harmless if unsure).

> "Linked: Yes" is the honest answer for signed-in users. Guests aren't linked, but Apple asks per data type, so answer for the account case.

---

## 4. Version 1.0 page (Distribution → iOS App → 1.0)

### Promotional text (170)
```
Find a food pantry or free meal anywhere in Indiana in a few taps. Tell FoodPath what you need and get a simple plan: where to go, when it's open and what to bring.
```

### Description (4000)
```
FoodPath helps you find free food anywhere in Indiana, with hundreds of food pantries and free meals across the state. Tell it what you need in your own words, answer a few short questions, and get a clear plan: where to go, when it's open, what to bring and how to get there.

MAKE A FOOD PLAN IN MINUTES
• Plan for today, tomorrow or any date
• Tap "I need food" or just type what you need
• FoodPath only asks the questions that change your plan, like which papers you have and how you'll travel
• See where to go, opening hours, what to bring and travel times by walking, bus, bike or car
• Tap Directions to open the route in Google Maps

FIND PANTRIES AND MEALS NEAR YOU
• Food pantries, free meals and other food help on a map and in a list
• Use your current location or type an address, town or ZIP code
• See which places may only serve certain people, or aren't open on the day you picked

SAVE AND SHARE
• Save plans to look at later
• Share a plan as a message or show it to a case worker
• Keep a simple meal history and ask "Can I eat this?" questions about food

ENGLISH AND SPANISH
• Switch between English and Spanish at any time, and write to FoodPath in either language

YOUR PRIVACY, YOUR CHOICE
• Use FoodPath as a guest with no account — nothing is saved
• With an account, you choose exactly what FoodPath keeps, and you can turn anything off at any time
• No ads, no tracking, and we never sell your information
• Delete your account and everything on it from inside the app

FOR FOOD PANTRY STAFF
Pantry staff can sign in with an invite-only provider account to keep their pantry's inventory and information up to date.

FoodPath is free. It does not give medical or nutrition advice, and place information can change — call ahead when you can. Need food right now? Call 211 any time, day or night.
```

### Keywords (100, comma-separated, no spaces after commas)
```
food pantry,food bank,free meals,soup kitchen,food assistance,Indiana,Indianapolis,hunger,groceries
```

### URLs
| Field | Value |
|---|---|
| Support URL | `https://d3h00dzj1rxf60.cloudfront.net/support.html` |
| Marketing URL (optional) | `https://d3h00dzj1rxf60.cloudfront.net/` |

### Other fields
| Field | Value |
|---|---|
| Version | `1.0` (matches `MARKETING_VERSION`) |
| Build | **1.0 (7)** (iPhone only; uploaded 2026-11-28: the calendar day is sent to the server as `visit_date`) |
| Android build | **1.0 (versionCode 2)** (signed AAB built 2026-11-29 with the upload key at `~/.config/foodpath/android/`; includes `visit_date`; `android/app/build/outputs/bundle/release/app-release.aab`, not yet uploaded to Play internal testing) |
| Copyright | `2026 [YOU: your name or organisation]` |
| Version release | **Manually release this version** |

---

## 5. App Review Information

**Sign-in required:** Yes — fill in a demo account.

**[YOU] Before submitting**, create two accounts in the production Cognito pools and confirm both can sign in from the TestFlight build:
1. A regular user, e.g. `appreview@…` (sign up in the app, then verify the email).
2. A pantry provider account in the CMS pool, invited to a test pantry (so the reviewer can see "Sign in as a food provider").

| Field | Value |
|---|---|
| User name | **[YOU]** |
| Password | **[YOU]** |
| Contact first/last name | **[YOU]** |
| Phone | **[YOU]** |
| Email | `foodpathsupport@gmail.com` (or yours) |

### Notes (paste, then fill in the provider login)
```
FoodPath helps people find free food pantries and meals across Indiana.

IMPORTANT – LOCATION: Results only cover Indiana. If you are testing outside Indiana, please do NOT use "Use my current location". When asked "Where are you starting from?", tap "Type an address instead" and enter ZIP code 46601 (South Bend, IN).

How to test:
1. Sign in with the demo account above, or tap "Try as a guest" (no account; nothing is saved).
2. On the Chat tab, tap "I need food" (or type "I need groceries for my family tomorrow").
3. Answer the short questions and tap "See your plan" to see where to go, hours, what to bring and travel times. "Directions" opens Google Maps.
4. Account tab: saved plans, privacy choices (Account → Privacy and saved data) and English/Spanish (EN · ES at the top).
5. Account deletion: Account → Manage account → Delete my account.

Native features: camera / photo library (optional meal photo for meal history), location (starting point), native map, keyboard handling.

Food pantry staff sign-in (invite-only): on the sign-in screen tap "Sign in as a food provider".
  Provider user: [YOU]
  Provider password: [YOU]

Camera and photos are optional and only used when the user chooses to add a meal photo. The app has no ads, tracking or in-app purchases.
```

---

## 6. Screenshots

The app is **iPhone only** (`TARGETED_DEVICE_FAMILY = 1`, from build 3), so only the iPhone set is needed:

| Set | Required size (portrait) | Simulator to use |
|---|---|---|
| iPhone 6.9" | 1320 × 2868 (1290 × 2796 also accepted) | iPhone 17 Pro Max / 16 Pro Max |

Take 3–10. Run the app in the simulator from Xcode, then: `xcrun simctl io booted screenshot ~/Desktop/shot1.png`

Suggested shots (set the simulator location to South Bend first: Features → Location → Custom Location → 41.6764, -86.2520):
1. Chat start screen ("I need food" + Planning for Today/Tomorrow)
2. A question being asked (papers / how you'll travel)
3. The finished plan card (where, hours, what to bring, travel times)
4. Map with nearby pantries
5. The same plan in Spanish
6. Privacy and saved data screen ("You choose what FoodPath keeps")
