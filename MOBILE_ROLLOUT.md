# Investee mobile API rollout

## Before replacing the current deployment

1. Keep one Railway instance with one Gunicorn worker and no preload. The scanner, per-file locks, content cache and rate counters are local to that worker. Adding a worker would duplicate scheduled jobs and break the write guarantees.
2. Check the mounted volume for any legacy online articles or uploaded files you want to retain. The app now uses bundled lessons. Older clients can no longer retrieve online lessons or images after the backend update. Archive any needed files on ephemeral storage before redeploying.
3. Register the Android and iOS apps for [Firebase App Check](https://firebase.google.com/docs/app-check/flutter/default-providers). Release builds request Play Integrity on Android and DeviceCheck on iOS. Other builds skip attestation by default. The Flutter compile-time switch is `INVESTEE_APP_CHECK`. No debug credentials are bundled.
4. Leave `APP_CHECK_MODE=monitor` initially. The backend verifies tokens when supplied and reports aggregate coverage in logs. Optionally limit acceptable Firebase app IDs with comma-separated `APP_CHECK_APP_IDS`. Once supported clients are returning valid tokens, `enforce` denies missing or invalid credentials on all app calls, including deletion. Older clients and unregistered sideloads will lose access. `off` disables the check. This is independent of the website login and subscription checks. See [Firebase custom backend verification](https://firebase.google.com/docs/app-check/custom-resource-backend).
5. `railway.toml` sets the HTTP probe to `/healthz`. Confirm the project uses this configuration file. A 200 means the enabled long-running job threads are alive. A 503 means startup is unfinished or a required thread stopped. This probe cannot detect blocked threads, stale quotes, expired Fyers credentials or delayed scans. The authenticated system overview exposes job status and universe metadata. No external alert destination is configured. See [Railway healthchecks](https://docs.railway.com/deployments/healthchecks).

## Defaults and tradeoffs

| Setting | Default | Effect |
| --- | --- | --- |
| `APP_VERIFY_RECOMMENDATIONS` | true | Require a verified email for signals and push registration. Existing registrations are retained. |
| `APP_REQUIRE_VERIFIED_EMAIL` | false | When true, also protect the other app feeds. Identity checks, unregistering and deleting the caller's own account remain available. Set both email controls to false to restore the former permissive mode. |
| `PUSH_MAX_DEVICES_PER_UID` | 10 | Cap new device tokens per account. Existing tokens can update preferences. The global cap remains 50,000. |
| `APP_IP_PER_MINUTE` | 600 | Shared IP traffic, burst up to 120 requests. |
| `APP_UID_PER_MINUTE` | 120 | Authenticated account traffic, burst up to 40. |
| `APP_WRITE_PER_MINUTE` | 12 | Device and account writes, burst up to six. |
| `APP_TRUST_RAILWAY_EDGE` | true on Railway, false elsewhere | Use [Railway's X-Real-IP](https://docs.railway.com/networking/public-networking/specs-and-limits) only behind the trusted edge. Disable this if clients can reach the listener directly. |

These rate limits are initial estimates. The response for an exhausted bucket is 429 with `Retry-After`. Each bucket is bounded to 20,000 keys. Restarting clears counters. The general body limit is 1 MiB, with 16 KiB for device/account calls. Website authentication settings are unchanged.

The backend checks [Firebase revocation](https://firebase.google.com/docs/auth/admin/manage-sessions) online for recommendations, account identity, device changes and deletion. Other reads verify the signed ID token locally and may accept it until expiry. A 401 triggers one client token refresh. Email and app verification denials use 403. Firebase Admin initialization retries on later requests with backoff from two seconds to five minutes.

## Caching and installation

The Flutter app scopes saved content to the signed-in account. A verified user with local access may see a labelled saved preview while recommendations load. A saved copy cannot trigger new alerts. An empty online result or access denial retires it. The market request budget is 18 seconds including retries.

Recommendations bypass the HTTP cache. The board requests current publications on opening, returning to Home, resuming, tapping a signal alert and receiving a relevant foreground push. A newer notification supersedes any pending read. While the board stays active, it checks again one minute after a request finishes to recover missed pushes and silent changes. Background delivery depends on the device, network, permission and alert settings.

The app reuses weekly reports for one hour and compliance details for 24 hours. Refresh manually to check earlier. After expiry or a manual refresh it sends the saved ETag when available. The API authenticates the request before returning 304 for unchanged data. The admin website always reads current data.

The Python version constraints reflect the existing local environment. They have not been resolved against the target Railway Python 3.11 environment. The installed [Fyers SDK](https://pypi.org/project/fyers-apiv3/3.1.12/) requires older Requests, aiohttp and setuptools releases. Pinning reproduces these constraints and does not remedy their security advisories. Review an SDK upgrade and dependency audit separately before production. Do not override the SDK's exact requirements in isolation.

No performance numbers are assumed. Release validation should cover low-end devices, notification navigation, sign-out during a refresh, offline and withdrawn recommendations, email and app verification, overlapping edits, volume persistence and traffic during market scans.
