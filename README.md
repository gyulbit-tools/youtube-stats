# youtube-stats

[한국어](README.ko.md)

A read-only CLI for the YouTube channel you authorize. It uses the YouTube Data API v3 for upload metadata and the YouTube Analytics API for channel reports. Run commands from the project directory.

## Install

Use Python 3.10 or newer. A virtual environment is recommended. The requirements include google-auth-oauthlib 1.5.0 or newer. Run the following with its Python interpreter active.

```sh
python -m pip install -r requirements.txt
python yt_stats.py --help
```

## Set up Google OAuth

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **YouTube Data API v3** and **YouTube Analytics API**.
2. Configure the OAuth consent screen. If the app is in Testing, add your Google account as a test user. For an external app in Testing, refresh tokens normally expire after seven days. Sign in again if Google confirms the grant was revoked or expired (`invalid_grant`). If the refresh request loses its connection or times out, check the connection and retry.
3. Create a **Desktop app** OAuth client and download its JSON. Save it as `client_secret.json` in the configuration directory. The default is `%LOCALAPPDATA%\youtube-stats` on Windows and `~/.config/youtube-stats` when `LOCALAPPDATA` is unset. Set `YOUTUBE_STATS_CONFIG_DIR` to use a different directory, such as a separate one for each channel.
4. Run `python yt_stats.py videos`, sign in as the owner of the channel you want to query, and grant the two read-only scopes. The browser completes OAuth through a local callback. The browser opens automatically and asks for consent when a new login is needed, including after reinstalling without the saved refresh token. Complete the browser callback within three minutes. If it does not finish, check your default browser and run the command again. The token exchange separately uses a 30-second connection and read timeout. When Google returns a refresh token, the CLI saves its authorization in an owner-only `token.json` in the same configuration directory. If Google returns no refresh token, check the app's access in your Google account and sign in again. Before saving, the CLI checks that the authorization can be loaded again. If a required scope is missing, the saved grant cannot be verified, or the API reports insufficient OAuth permissions, the command exits with status 1. In the configuration directory, rename any existing `token.json` to keep a backup. Remove the app's access in your Google account, run the command again, and grant both the YouTube and the YouTube Analytics read-only permissions. The stored scopes reflect the granted scopes when the SDK reports them; older files that overstate the grant cannot be identified from the file alone. Keep both files outside the repository.

## Use

```sh
python yt_stats.py videos --json
python yt_stats.py summary --by day --start 2025-01-01 --end 2025-01-28
python yt_stats.py traffic --video=YOUR_VIDEO_ID
python yt_stats.py retention --video=YOUR_VIDEO_ID --raw --audience all --json
python yt_stats.py sources --type YT_SEARCH
```

Replace `YOUR_VIDEO_ID` with a video ID from `videos`. For an ID that starts with a hyphen, use `--video=-ID`. Supply a single 11-character video ID using ASCII letters, digits, hyphens, or underscores. Other reports include `daily`, `audience`, `geo`, `device`, `subs`, and `top`. With `top --video=YOUR_VIDEO_ID`, the report shows the selected video's totals for the period. To see individual options, run `python yt_stats.py retention --help` or use the report name of your choice. Some table and JSON column labels and diagnostic messages are in Korean.

In Windows PowerShell 5.1, set the console encoding before piping UTF-8 JSON:

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
python yt_stats.py videos --json | ConvertFrom-Json
```

## Limits

- A 403 containing multiple reasons can hide a rate-limit reason, and `servingLimitExceeded` is not recognized as a stop condition; `videos` may send further requests.
- If daily quota runs out while listing uploads, `videos` may still start detail requests for IDs already collected.

- If a saved OAuth session has no refresh token, an HTTP 401 can result in connection retry guidance. Rename `token.json` to keep a backup, then rerun the command to sign in again.

- If the daily API quota is exhausted during a `videos` detail batch, the remaining batches can still be requested before the command exits 1.

- The selected channel comes from Google OAuth. Date filters use Pacific time and default to 28 days ending yesterday. Data may lag and reports may omit rows or optional fields. Analytics responses need headers for the requested dimensions and required metrics, even when they have no rows. Retention metrics may be missing. The `videos` publication date column shows the UTC date from [YouTube's `snippet.publishedAt`](https://developers.google.com/youtube/data/reference/rest/v3/videos#snippet.publishedAt). For a private upload viewed by its owner, including a scheduled video before it goes public, and for a video uploaded as unlisted, YouTube can return the upload date here. To include a public video's first day in an Analytics report, use the Pacific date of its publication time for `--start`.
- Retention queries organic views by default. `--audience all` includes ad views and `--raw` emits the API's retention points, with a seconds column if the requested video's duration is available. Missing retention metrics appear as blank cells or JSON `null`. Bucket averages use the available values for each metric.
- API quotas, permissions, and supported metric combinations apply. `reach` requests thumbnail impressions and click-through rate. The Analytics API does not expose these metrics through `reports.query`. View them in YouTube Studio. Detail reports such as `sources` and `top` cap the number of rows. In `videos`, unavailable counts appear as blank cells or JSON `null`.
- An API failure exits with status 1. Some reports can emit partial results when a secondary request fails. On HTTP 429 or a 403 with `rateLimitExceeded` or `userRateLimitExceeded`, `videos` stops sending requests and emits any detail rows already collected. If the limit is reached during the uploads list, it skips details and emits an empty result. Retry after the rate limit clears. In a `videos` detail batch, missing, duplicate, or unrequested videos produce a diagnostic. The CLI keeps one valid row per requested ID. `top` keeps valid ranking rows and shows missing titles as blanks with a diagnostic. With `--json`, stdout carries results and stderr carries diagnostics. Check the exit status to detect partial results or failure. In `device --json`, each successful report is an array and each failed report is `{"오류": "message"}`. The error also appears on stderr and the command exits 1.

- On Windows with EFS support, encryption applied only to an existing `token.json` may not survive token replacement. Windows 11 Home does not provide EFS.
- On Linux, a power loss immediately after saving a token may leave the new `token.json` absent after reboot: file contents are synced, but the replacement directory entry is not guaranteed durable.
- If the SDK refreshes credentials during an API request, the refreshed token is used for that request when it still has both required permissions. That refresh is kept in memory. The saved token is updated by the CLI's own login or startup refresh.
- The three-minute OAuth callback limit applies to waiting for a connection. After connecting, a browser that never completes its HTTP request can make the CLI wait longer.
- `top` can show duplicate ranking rows if the API returns duplicates. Empty titles stay blank; the last title wins for duplicate IDs. A ranking row with the wrong number of columns causes exit 1 without ranking output.
- Analytics metric ranges are not fully validated, so invalid view counts or retention values can appear in results. Control characters such as backspace in titles can change table display depending on the terminal.

- If an existing token file is unreadable or malformed, login may replace it; back it up before recovering it. Additional permissions already granted to the same OAuth client can be included in refresh requests.
- Replacing `client_secret.json` does not switch an existing cached token to the new client; use a separate configuration directory. Removing app access may revoke other authorizations for the same Google Cloud project.
- An exFAT or FAT32 configuration volume cannot enforce the documented owner-only token protection; use a volume supporting access control lists.
- An invalid video ID returned by an API response can be printed even though a later command rejects it.

- If the token endpoint returns `invalid_client` or `invalid_scope`, refresh can still report a connection error. Check the desktop OAuth client configuration for `invalid_client` and the requested and granted scopes for `invalid_scope`.
- If a token is rejected during an API request and refresh confirms revocation, a multi-report or batched command can repeat refresh for the remaining requests before it exits with status 1.
- For options that take one value, repeating the same option uses only the last value. Earlier values must pass argument parsing.
- Table width is estimated. Terminals that render joined emoji as separate glyphs or use different cell widths can still show misaligned columns.


## Offline tests

```sh
python -B -m unittest discover -s tests -v
```

The tests use simulated API responses and need the dependencies above.

MIT license. See [LICENSE](LICENSE).
Instagram: [@gyulbit.music](https://www.instagram.com/gyulbit.music/) · X: [@gyulbit_music](https://x.com/gyulbit_music) · YouTube: [@gyulbit_music](https://www.youtube.com/@gyulbit_music)
