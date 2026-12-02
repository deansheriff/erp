# Kxmeleon employee app

The phone app for employees: clocking in (also without signal), attendance, the inbox,
announcements, and their own settings. React Native with Expo SDK 58 and Expo Router,
talking to the server's `/api/v1` (ADR 0036, docs/MOBILE.md). Screens are designed in
Google Stitch first; each is listed under `app.*` in design/stitch/screens.yaml.

## Run it

```powershell
cd mobile
npm install
npx expo start
```

Scan the QR code with a development build of the app on your phone, then enter your
organisation's address (for example `erp.sherpackage.com`) and sign in. `npx expo start
--web` shows the screens in a browser, but the browser can't call another server (no CORS)
and has no camera, location or push.

Push notifications, the camera and biometric unlock need a development build rather than
Expo Go:

```powershell
npx eas-cli@latest init
npx eas-cli@latest build --profile development --platform android
```

`eas init` links the app to an Expo account and adds the project id that push needs.
Publishing to the stores needs the organisation's own Apple and Google developer accounts.

## Check it

```powershell
npm run typecheck
npm test
npx expo-doctor
```

## Where things are

- `src/app/` — the screens (every file is a route; `(tabs)` is the bottom tab bar).
- `src/components/` — shared pieces in the Kxmeleon style.
- `src/lib/session.tsx` — server address, sign-in, the device session, unlock.
- `src/lib/clock.tsx`, `src/lib/clockQueue.ts` — clocking and the offline queue.
- `src/lib/api.ts` — the JSON API client and its errors.
