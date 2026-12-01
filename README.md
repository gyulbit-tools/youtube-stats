# youtube-stats

[한국어](README.ko.md)

A read-only CLI for the YouTube channel you authorize. It uses the YouTube Data API v3 for upload metadata and the YouTube Analytics API for channel reports. Run commands from the project directory.

## Install

Use Python 3.10 or newer. A virtual environment is recommended. Run the following with its Python interpreter active.

```sh
python -m pip install -r requirements.txt
python yt_stats.py --help
```

## Set up Google OAuth

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **YouTube Data API v3** and **YouTube Analytics API**.
2. Configure the OAuth consent screen. If the app is in Testing, add your Google account as a test user.
3. Create a **Desktop app** OAuth client and download its JSON. Save it as `client_secret.json` in the configuration directory. The default is `%LOCALAPPDATA%\youtube-stats` on Windows and `~/.config/youtube-stats` when `LOCALAPPDATA` is unset. Set `YOUTUBE_STATS_CONFIG_DIR` to use a different directory, such as a separate one for each channel.
4. Run `python yt_stats.py videos`, sign in as the owner of the channel you want to query, and grant the two read-only scopes. The browser completes OAuth through a local callback. The CLI saves its authorization in `token.json` in the same configuration directory. Keep both files outside the repository.

## Use

```sh
python yt_stats.py videos --json
python yt_stats.py summary --by day --start 2025-01-01 --end 2025-01-28
python yt_stats.py traffic --video YOUR_VIDEO_ID
python yt_stats.py retention --video YOUR_VIDEO_ID --raw --audience all --json
python yt_stats.py sources --type YT_SEARCH
```

Replace `YOUR_VIDEO_ID` with a video ID from `videos`. Other reports include `daily`, `audience`, `geo`, `device`, `subs`, and `top`. To see individual options, run `python yt_stats.py retention --help` or use the report name of your choice. Some table and JSON column labels and diagnostic messages are in Korean.

## Limits

- The selected channel comes from Google OAuth. Date filters use Pacific time and default to 28 days ending yesterday. Data may lag and reports may omit rows or fields.
- Retention queries organic views by default. `--audience all` includes ad views and `--raw` emits the API's retention points, with a seconds column if the video duration is available.
- API quotas, permissions, and supported metric combinations apply. `reach` requests thumbnail impressions and click-through rate. If the API rejects those metrics, check them in YouTube Studio. Detail reports such as `sources` and `top` cap the number of rows.
- An API failure exits with status 1. Some reports can emit partial results when a secondary request fails. Inspect the exit status when scripting around `--json`.

## Offline tests

```sh
python -B -m unittest discover -s tests -v
```

The tests use simulated API responses and need the dependencies above.

MIT license. See [LICENSE](LICENSE).
