# Investee mobile API rollout

## Before replacing the current deployment

1. Keep one Railway instance with one Gunicorn worker and no preload. The scanner, per-file locks, content cache and rate counters are local to that worker. Adding a worker would duplicate scheduled jobs and break the write guarantees.
2. Confirm the volume mount and preserve existing raster files from `static/uploads/` before the old deployment disappears. Copy them with their existing filenames to `<volume>/uploads/`. Replace any SVG references with raster images. An ephemeral filesystem from an old deployment cannot be recovered by the new code. See [Railway volumes](https://docs.railway.com/volumes).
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

New uploads accept still JPEG, PNG, WebP and GIF files. Each file must be at most 5 MiB before and after re-encoding, at most 12 megapixels and at most 8192 pixels per side. Still GIFs become PNGs. Images are decoded and re-encoded with [Pillow](https://pillow.readthedocs.io/en/stable/reference/Image.html) following [OWASP upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html). The upload root uses `PERSISTENT_DATA_DIR`, then `RAILWAY_VOLUME_MOUNT_PATH`, then local `instance/`. The local fallback is temporary on Railway. An explicitly configured but unwritable directory returns a storage error.

## Caching and installation

The Flutter app shows saved content for the current account while refreshing it. Old entries without an account ID are ignored. Saved recommendations require local access and a verified email, remain labelled as saved and cannot trigger new alerts. They can still be out of date until refreshed. Online empty results and access denials retire the saved copy. The maximum market request budget is 18 seconds including retries. The server rechecks publication windows on reads and uses private ETags for Learn, reports, insights and compliance. Recommendations never enter the HTTP response cache.

The Python version constraints reflect the existing local environment, with Pillow added for uploads. They have not been resolved against the target Railway Python 3.11 environment. The installed [Fyers SDK](https://pypi.org/project/fyers-apiv3/3.1.12/) requires older Requests, aiohttp and setuptools releases. Pinning reproduces these constraints and does not remedy their security advisories. Review an SDK upgrade and dependency audit separately before production. Do not override the SDK's exact requirements in isolation.

No performance numbers are assumed. Release validation should cover low-end devices, notification navigation, sign-out during a refresh, offline and withdrawn recommendations, email and app verification, overlapping edits, volume persistence and traffic during market scans.
