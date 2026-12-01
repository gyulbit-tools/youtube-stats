"""youtube-stats 오프라인 재현 시험. API는 가짜로 바꾸고 네트워크와 자격 증명은 쓰지 않는다.

실행: .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import contextlib
import datetime as real_dt
import importlib
import io
import json
import os
import sys
import types
import unittest
import unittest.mock

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC)

import httplib2  # noqa: E402  googleapiclient 의존성이라 venv에 있다
from googleapiclient.errors import HttpError  # noqa: E402

yt_stats = importlib.import_module("yt_stats")


class FakeDate(real_dt.date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 19)


fake_dt = types.SimpleNamespace(**{k: getattr(real_dt, k) for k in dir(real_dt) if not k.startswith("__")})
fake_dt.date = FakeDate


def http_error(status=400, msg="bad request"):
    resp = httplib2.Response({"status": str(status)})
    resp.reason = msg
    return HttpError(resp, json.dumps({"error": {"message": msg}}).encode())


def run_main(module, argv):
    """module.main()을 argv로 돌리고 (stdout, 종료 코드)를 돌려준다."""
    buf = io.StringIO()
    code = 0
    old_argv = sys.argv
    sys.argv = ["prog"] + argv
    try:
        with contextlib.redirect_stdout(buf):
            try:
                module.main()
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        sys.argv = old_argv
    return buf.getvalue(), code


class Patch:
    """모듈 속성을 잠시 바꾼다."""

    def __init__(self, obj, **kw):
        self.obj, self.kw, self.old = obj, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.obj, k)
            setattr(self.obj, k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.obj, k, v)


def curve_rows(values):
    """values[k-1]이 k% 칸 값인 100칸 응답. relativeRetentionPerformance는 0.5로 둔다."""
    return [[k / 100, v, 0.5] for k, v in enumerate(values, start=1)]


# ---------------------------------------------------------------- yt_stats

def utc(s):
    return real_dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


# 서울 11/19 21:00 = 태평양 11/19 04:00. 기본 「어제」는 11/18
EVENING_UTC = utc("2026-11-19T12:00:00Z")


class DateDefaults(unittest.TestCase):
    def capture(self, argv, now=EVENING_UTC):
        seen = {}

        def fake_query(args, *a, **kw):
            seen["start"], seen["end"] = args.start, args.end
            return ["day", "views"], []

        with Patch(yt_stats, query=fake_query, utc_now=lambda: now):
            _, code = run_main(yt_stats, argv)
        return seen, code

    def test_no_dates(self):
        seen, code = self.capture(["daily"])
        self.assertEqual((seen["start"], seen["end"]), ("2026-10-22", "2026-11-18"))

    def test_seoul_morning_uses_pacific_yesterday(self):
        # 서울 11/19 09:00 = 태평양 11/18 16:00. 태평양 기준으로 끝난 어제는 11/17
        seen, _ = self.capture(["daily"], now=utc("2026-11-19T00:00:00Z"))
        self.assertEqual((seen["start"], seen["end"]), ("2026-10-21", "2026-11-17"))

    def test_pc_date_not_used(self):
        # PC 날짜가 무엇이든 기본값은 utc_now에서만 나온다
        with Patch(yt_stats, dt=fake_dt):
            seen, _ = self.capture(["daily"], now=utc("2026-11-19T00:00:00Z"))
        self.assertEqual(seen["end"], "2026-11-17")

    def test_end_only_moves_start(self):
        seen, _ = self.capture(["daily", "--end", "2026-11-15"])
        self.assertEqual(seen["start"], "2026-10-19")

    def test_old_end_not_reversed(self):
        seen, _ = self.capture(["daily", "--end", "2026-10-15"])
        self.assertEqual(seen["start"], "2026-09-18")

    def test_explicit_start_kept(self):
        seen, _ = self.capture(["daily", "--start", "2026-11-01", "--end", "2026-11-15"])
        self.assertEqual((seen["start"], seen["end"]), ("2026-11-01", "2026-11-15"))


class RetentionBuckets(unittest.TestCase):
    def run_retention(self, rows, extra=()):
        with Patch(yt_stats, query=lambda *a, **kw: (["elapsedVideoTimeRatio", "audienceWatchRatio",
                                                      "relativeRetentionPerformance"], rows)):
            return run_main(yt_stats, ["retention", "--video", "XXXXXXXXXXX", "--json"] + list(extra))

    def test_first_bucket_has_ten_points(self):
        vals = [1.0 if k == 10 else 0.0 for k in range(1, 101)]
        out, _ = self.run_retention(curve_rows(vals))
        data = json.loads(out)
        self.assertAlmostEqual(data[0]["audienceWatchRatio(평균)"], 0.1)

    def test_every_bucket_ten_points(self):
        out, _ = self.run_retention(curve_rows([float(k) for k in range(1, 101)]))
        data = json.loads(out)
        self.assertEqual(len(data), 10)
        for b, row in enumerate(data):
            self.assertAlmostEqual(row["audienceWatchRatio(평균)"], 10 * b + 5.5, msg=row["구간"])


class RetentionAudience(unittest.TestCase):
    def capture(self, argv):
        seen = {}

        def fake_query(args, metrics, dims=None, sort=None, filters=None, max_results=None):
            seen["filters"] = filters
            return ["elapsedVideoTimeRatio", "audienceWatchRatio", "relativeRetentionPerformance"], \
                curve_rows([1.0] * 100)

        with Patch(yt_stats, query=fake_query):
            out, code = run_main(yt_stats, argv)
        return seen, out, code

    def test_default_is_organic_and_labeled(self):
        seen, out, code = self.capture(["retention", "--video", "XXXXXXXXXXX"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["filters"], "audienceType==ORGANIC")
        self.assertIn("자연 유입", out.splitlines()[0])

    def test_all_has_no_audience_filter(self):
        seen, out, code = self.capture(["retention", "--video", "XXXXXXXXXXX", "--audience", "all", "--json"])
        self.assertEqual(code, 0)
        self.assertIsNone(seen["filters"])
        self.assertEqual(json.loads(out)[0]["audience"], "all")

    def test_json_rows_name_audience(self):
        _, out, _ = self.capture(["retention", "--video", "XXXXXXXXXXX", "--json"])
        self.assertEqual(json.loads(out)[0]["audience"], "organic")


class JsonAndExit(unittest.TestCase):
    def test_device_json_parses(self):
        def fake_query(args, metrics, dim=None, *a, **kw):
            return [dim, "views"], [["MOBILE" if dim == "deviceType" else "WATCH", 10]]

        with Patch(yt_stats, query=fake_query):
            out, code = run_main(yt_stats, ["device", "--json"])
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data["deviceType"][0]["views"], 10)
        self.assertIn("insightPlaybackLocationType", data)

    def test_api_error_exit_code(self):
        def fake_query(*a, **kw):
            raise http_error(400)

        with Patch(yt_stats, query=fake_query):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                out, code = run_main(yt_stats, ["daily", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("오류 400", err.getvalue())

    def test_device_partial_error_exit_code(self):
        def fake_query(args, metrics, dim=None, *a, **kw):
            if dim == "insightPlaybackLocationType":
                raise http_error(400)
            return [dim, "views"], [["MOBILE", 10]]

        with Patch(yt_stats, query=fake_query):
            out, code = run_main(yt_stats, ["device", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["deviceType"][0]["views"], 10)

    def test_videos_json_counts_are_numbers(self):
        class Call:
            def __init__(self, result):
                self.result = result

            def execute(self):
                return self.result

        class Res:
            def __init__(self, fn):
                self.fn = fn

            def list(self, **kw):
                return Call(self.fn(**kw))

        yt = types.SimpleNamespace(
            channels=lambda: Res(lambda **kw: {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]}),
            playlistItems=lambda: Res(lambda **kw: {"items": [{"contentDetails": {"videoId": "V1"}}]}),
            videos=lambda: Res(lambda **kw: {"items": [{"id": "V1", "snippet": {"title": "t", "publishedAt": "2026-10-12T00:00:00Z"},
                                                        "statistics": {"viewCount": "123", "likeCount": "4", "commentCount": "0"}}]}),
        )
        with Patch(yt_stats, build_service=lambda *a: yt):
            out, code = run_main(yt_stats, ["videos", "--json"])
        row = json.loads(out)[0]
        self.assertEqual((row["조회수"], row["좋아요"], row["댓글"]), (123, 4, 0))

    def test_sources_shows_limit_note(self):
        with Patch(yt_stats, query=lambda *a, **kw: (["insightTrafficSourceDetail", "views"],
                                                     [["q%d" % i, 1] for i in range(25)])):
            out, _ = run_main(yt_stats, ["sources"])
        self.assertIn("상위 25개", out)


class PacificDate(unittest.TestCase):
    def test_cases(self):
        f = yt_stats.pacific_date
        self.assertEqual(f("2026-10-27T01:00:00Z"), "2026-10-26")  # PDT, UTC-7
        self.assertEqual(f("2026-10-27T08:00:00Z"), "2026-10-27")
        self.assertEqual(f("2026-11-01T08:59:00Z"), "2026-11-01")  # PDT 01:59
        self.assertEqual(f("2026-11-01T09:00:00Z"), "2026-11-01")  # PST 01:00
        self.assertEqual(f("2026-11-13T07:59:59Z"), "2026-11-12")  # PST, UTC-8
        self.assertEqual(f("2026-03-08T09:59:00Z"), "2026-03-08")  # PST 01:59
        self.assertEqual(f("2026-03-08T10:00:00Z"), "2026-03-08")  # PDT 03:00
        self.assertEqual(f("2026-07-01T06:59:00.000Z"), "2026-06-30")




SUMMARY_METRICS = ["views", "estimatedMinutesWatched", "averageViewDuration",
                   "averageViewPercentage", "subscribersGained", "subscribersLost"]
DAILY_COLUMNS = ["day", "views", "estimatedMinutesWatched", "averageViewDuration", "subscribersGained"]
TOP_COLUMNS = ["video", "views", "estimatedMinutesWatched", "averageViewPercentage", "subscribersGained"]


def analytics_response(names, **body):
    return {"columnHeaders": [{"name": name} for name in names], **body}

class AnalyticsCli(unittest.TestCase):
    def test_summary_parses_args_and_response(self):
        api = unittest.mock.Mock()
        request = api.reports.return_value.query
        request.return_value.execute.return_value = analytics_response(
            ["day", *SUMMARY_METRICS], rows=[["2025-01-03", 12, 20, 30, 40, 50, 0]])
        argv = ["summary", "--by", "day", "--start", "2025-01-01",
                "--end", "2025-01-03", "--video", "VIDEO_IDabc", "--json"]
        with Patch(yt_stats, build_service=lambda *args: api):
            out, code = run_main(yt_stats, argv)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [dict(zip(["day", *SUMMARY_METRICS], ["2025-01-03", 12, 20, 30, 40, 50, 0]))])
        params = request.call_args.kwargs
        self.assertEqual(params["ids"], "channel==MINE")
        self.assertEqual(params["dimensions"], "day")
        self.assertEqual(params["filters"], "video==VIDEO_IDabc")
        self.assertEqual((params["startDate"], params["endDate"]), ("2025-01-01", "2025-01-03"))

    def test_invalid_dates_stop_before_api(self):
        builder = unittest.mock.Mock()
        with Patch(yt_stats, build_service=builder):
            _, code = run_main(yt_stats, ["summary", "--start", "2025-01-04", "--end", "2025-01-03"])
        self.assertEqual(code, 1)
        builder.assert_not_called()


class RepairRegression(unittest.TestCase):
    def invoke(self, argv):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            output, code = run_main(yt_stats, argv)
        return code, output, errors.getvalue()

    def analytics(self, *bodies):
        api = unittest.mock.Mock()
        request = api.reports.return_value.query
        request.return_value.execute.side_effect = bodies
        return api, request

    def test_json_primary_diagnostics_are_safe(self):
        marker = "synthetic-private-diagnostic"
        for argv, status in ((["daily", "--json"], 1), (["summary", "--by", marker], 2)):
            with Patch(yt_stats, query=unittest.mock.Mock(side_effect=http_error(400, marker))):
                code, out, err = self.invoke(argv)
            self.assertEqual(code, status)
            self.assertEqual(out, "")
            self.assertTrue(err)
            self.assertNotIn(marker, err)

    def test_videos_distinguishes_scope_denial_from_quota_failure(self):
        for reason, expected in (
            ("insufficientPermissions", "읽기 권한에 모두 동의"),
            ("quotaExceeded", "할당량"),
            ("dailyLimitExceeded", "할당량"),
            ("rateLimitExceeded", "간격"),
            ("userRateLimitExceeded", "간격"),
            ("other", "API 요청 실패"),
        ):
            with self.subTest(reason=reason):
                response = httplib2.Response({"status": "403"})
                error = HttpError(response, json.dumps({"error": {
                    "message": "private provider text", "errors": [{"reason": reason}],
                    "details": [{"reason": "OTHER_DETAIL"}],
                }}).encode())
                service = unittest.mock.Mock()
                service.channels.return_value.list.return_value.execute.side_effect = error
                with unittest.mock.patch.object(yt_stats, "build_service", return_value=service):
                    code, out, err = self.invoke(["videos", "--json"])
                self.assertEqual((code, out), (1, ""))
                self.assertIn(expected, err)
                self.assertNotIn("private provider text", err)

    def test_request_error_has_no_original_exception_chain(self):
        raw = http_error(400, "synthetic-private-provider-message")
        raw.uri = "https://example.invalid/synthetic-private-request"
        with self.assertRaises(yt_stats.ApiError) as caught:
            yt_stats.execute(unittest.mock.Mock(side_effect=raw))
        self.assertEqual(caught.exception.status, 400)
        self.assertIsNone(caught.exception.__cause__)
        self.assertIsNone(caught.exception.__context__)
        self.assertNotIn("synthetic-private", str(caught.exception))

    def test_oauth_prompt_and_log_do_not_contaminate_json(self):
        import logging
        import pathlib
        import tempfile
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        marker = "synthetic-oauth-private"
        log = io.StringIO()
        handler = logging.StreamHandler(log)
        service, _ = self.analytics(analytics_response(SUMMARY_METRICS, rows=[]))
        flow = unittest.mock.Mock()
        flow.run_local_server.side_effect = lambda **kwargs: login(kwargs)

        def login(kwargs):
            logging.getLogger("requests_oauthlib.oauth2_session").warning(marker)
            logging.getLogger("google_auth_oauthlib.flow").warning(marker)
            if kwargs.get("authorization_prompt_message", True):
                print(marker)
            return Credentials("fixture", refresh_token="fixture-refresh", client_id="fixture-client",
                               client_secret="fixture-secret", scopes=yt_stats.SCOPES)

        root = logging.getLogger()
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            secret = pathlib.Path(directory) / "client_secret.json"
            secret.touch()
            root.addHandler(handler)
            try:
                with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(secret),
                           TOKEN_PATH=os.path.join(directory, "token.json"),
                           build_service=lambda *a: (yt_stats.get_credentials(), service)[1]), \
                     unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow):
                    code, out, err = self.invoke(["summary", "--json"])
            finally:
                root.removeHandler(handler)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [])
        self.assertNotIn(marker, out + err + log.getvalue())

    def test_revoked_grant_preserves_cache_until_relogin_saves_new_token(self):
        import pathlib
        import tempfile
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.exceptions import RefreshError

        expired = real_dt.datetime(2000, 1, 1)
        old = Credentials("fixture", refresh_token="fixture-refresh", client_id="fixture-client",
                          client_secret="fixture-secret", expiry=expired, scopes=yt_stats.SCOPES)
        access_only = Credentials("fixture-login", client_id="fixture-client", client_secret="fixture-secret",
                                  scopes=yt_stats.SCOPES)
        flow = unittest.mock.Mock()

        new = Credentials("fixture-new", refresh_token="fixture-new-refresh", client_id="fixture-client",
                          client_secret="fixture-secret", scopes=yt_stats.SCOPES,
                          expiry=real_dt.datetime.now(real_dt.timezone.utc).replace(tzinfo=None)
                          + real_dt.timedelta(hours=1))
        flow.run_local_server.side_effect = [access_only, new]
        refresh_attempts = []

        def refresh(creds, request):
            refresh_attempts.append(creds.refresh_token)
            if creds.refresh_token == old.refresh_token:
                raise RefreshError("invalid_grant: revoked")
            self.fail("The newly saved credentials should load without refreshing")

        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            token = pathlib.Path(directory) / "token.json"
            token.write_text(old.to_json(), encoding="utf-8")
            before = token.read_bytes()
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(token), TOKEN_PATH=str(token)), \
                 unittest.mock.patch.object(Credentials, "refresh", refresh), \
                 unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), \
                 contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(yt_stats.ApiError, "갱신 토큰"):
                    yt_stats.get_credentials()
                self.assertEqual(token.read_bytes(), before)
                self.assertEqual(yt_stats.get_credentials().refresh_token, new.refresh_token)
                saved = Credentials.from_authorized_user_file(token)
                self.assertEqual((saved.token, saved.refresh_token), (new.token, new.refresh_token))
                cached = yt_stats.get_credentials()
                self.assertTrue(cached.valid)
                self.assertEqual((cached.token, cached.refresh_token), (new.token, new.refresh_token))
        self.assertEqual(refresh_attempts, [old.refresh_token, old.refresh_token])
        self.assertEqual(flow.run_local_server.call_count, 2)

    def test_oauth_callback_wait_is_bounded_and_reports_failure(self):
        from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError

        flow = unittest.mock.Mock()
        flow.run_local_server.side_effect = WSGITimeoutError("synthetic callback timeout")
        status_api, _ = self.analytics({"columnHeaders": [{"name": "views"}]})
        with Patch(yt_stats, SECRET_PATH=__file__, TOKEN_PATH=__file__ + ".missing",
                   build_service=lambda *a: (yt_stats.get_credentials(), status_api)[1]), \
             unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow):
            code, out, err = self.invoke(["summary", "--json"])
        self.assertEqual(flow.run_local_server.call_args.kwargs.get("timeout_seconds"), 180)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("기본 브라우저", err)
        self.assertNotIn("synthetic callback", err)

    def test_token_write_failure_preserves_existing_bytes(self):
        import errno
        import pathlib
        import tempfile
        from google.oauth2.credentials import Credentials

        creds = unittest.mock.Mock(expired=True, refresh_token="fixture", scopes=yt_stats.SCOPES, granted_scopes=None)
        creds.valid = False
        creds.refresh.side_effect = lambda request: setattr(creds, "valid", True)
        creds.to_json.side_effect = OSError(errno.ENOSPC, "synthetic write failure")
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            token = pathlib.Path(directory) / "token.json"
            token.write_bytes(b'{"old":true}')
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(token), TOKEN_PATH=str(token)), \
                 unittest.mock.patch.object(Credentials, "from_authorized_user_file", return_value=creds):
                with self.assertRaises(OSError):
                    yt_stats.get_credentials()
            self.assertEqual(token.read_bytes(), b'{"old":true}')
            self.assertEqual(list(token.parent.iterdir()), [token])

    @unittest.skipUnless(os.name == "nt", "Windows DACL")
    def test_windows_token_creation_and_replacement_are_owner_only(self):
        import pathlib
        import subprocess
        import tempfile
        from google_auth_oauthlib.flow import InstalledAppFlow

        command = ("$acl = Get-Acl -LiteralPath $env:YOUTUBE_ACL_TEST_FILE; "
                   "$rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])); "
                   "if ($acl.AreAccessRulesProtected -and $rules.Count -eq 1 -and "
                   "$rules[0].IdentityReference.Value -eq 'S-1-3-4' -and "
                   "$rules[0].AccessControlType -eq 'Allow' -and -not $rules[0].IsInherited) { exit 0 }; exit 1")
        shell = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        from google.oauth2.credentials import Credentials

        flow = unittest.mock.Mock()
        fresh = Credentials("fixture", refresh_token="fixture-refresh", client_id="fixture-client",
                            client_secret="fixture-secret", scopes=yt_stats.SCOPES)
        flow.run_local_server.return_value = fresh
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            base = pathlib.Path(directory)
            secret, token = base / "client_secret.json", base / "token.json"
            secret.touch()
            for existing in (False, True):
                if existing:
                    token.unlink()
                    token.write_bytes(b"invalid fixture JSON")
                with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(secret), TOKEN_PATH=str(token)), \
                     unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), \
                     contextlib.redirect_stderr(io.StringIO()):
                    yt_stats.get_credentials()
                check = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                       env=dict(os.environ, YOUTUBE_ACL_TEST_FILE=str(token)),
                                       capture_output=True, timeout=20)
                self.assertEqual(check.returncode, 0, check.stderr.decode(errors="replace"))
                self.assertTrue(json.loads(token.read_bytes()) == json.loads(fresh.to_json()))

    def test_staging_flush_failure_keeps_original_and_removes_temp(self):
        import errno
        import pathlib
        import tempfile
        from google_auth_oauthlib.flow import InstalledAppFlow

        from google.oauth2.credentials import Credentials

        flow = unittest.mock.Mock()
        fresh = Credentials("fixture", refresh_token="fixture-refresh", client_id="fixture-client",
                            client_secret="fixture-secret", scopes=yt_stats.SCOPES)
        flow.run_local_server.return_value = fresh
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            base = pathlib.Path(directory)
            secret, token = base / "client_secret.json", base / "token.json"
            secret.touch()
            previous = b"old fixture bytes"
            token.write_bytes(previous)
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(secret), TOKEN_PATH=str(token)), \
                 unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), \
                 unittest.mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "fixture")), \
                 contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(OSError):
                    yt_stats.get_credentials()
            self.assertEqual(token.read_bytes(), previous)
            self.assertEqual({item.name for item in base.iterdir()}, {secret.name, token.name})

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_posix_token_created_with_owner_only_permissions(self):
        import pathlib
        import stat
        import tempfile
        with tempfile.TemporaryDirectory(dir=SRC) as parent:
            directory = pathlib.Path(parent) / "config"
            token = directory / "token.json"
            old_mask = os.umask(0o022)
            try:
                with Patch(yt_stats, CONF_DIR=str(directory), TOKEN_PATH=str(token)):
                    yt_stats.save_token("{}")
                    self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
                    self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o600)
                    token.chmod(0o644)
                    yt_stats.save_token('{"new":true}')
                    self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o600)
            finally:
                os.umask(old_mask)

    def test_http_success_error_body_fails_primary_and_partial_reports(self):
        success = analytics_response(["deviceType", "views"], rows=[["MOBILE", 10]])
        failure = {"error": {"code": 403, "message": "synthetic-private-provider-message"}}
        api, _ = self.analytics(failure)
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["summary", "--json"])
        self.assertEqual((code, out), (1, ""))
        self.assertNotIn("synthetic-private", err)
        api, _ = self.analytics(success, failure)
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, _ = self.invoke(["device", "--json"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["deviceType"], [{"deviceType": "MOBILE", "views": 10}])
        self.assertIn("오류", data["insightPlaybackLocationType"])

    def test_rows_omission_differs_from_malformed_rows_and_nonfinite(self):
        for invalid in ("bad", {}, None, [[float("inf")]], [[float("nan")]]):
            with self.subTest(invalid=invalid):
                api, _ = self.analytics(analytics_response(DAILY_COLUMNS, rows=invalid))
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, _ = self.invoke(["daily", "--json"])
                self.assertEqual((code, out), (1, ""))
        api, _ = self.analytics(analytics_response(DAILY_COLUMNS))
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, _ = self.invoke(["daily", "--json"])
        self.assertEqual((code, json.loads(out)), (0, []))

    def test_analytics_requires_headers_even_without_rows(self):
        for body in ({}, {"columnHeaders": []}, {"rows": [[]]}):
            with self.subTest(body=body):
                api, _ = self.analytics(body)
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, err = self.invoke(["daily", "--json"])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("columnHeaders", err)

    def test_retention_keeps_sparse_points_and_averages_by_metric(self):
        response = (["audienceWatchRatio", "elapsedVideoTimeRatio", "relativeRetentionPerformance"],
                    [[0.75, 0.01], [0.25, 0.02, 0.5]])
        builder = unittest.mock.Mock()
        builder.return_value.videos.return_value.list.return_value.execute.return_value = {"items": []}
        with Patch(yt_stats, query=lambda *a, **k: response, build_service=builder):
            code, out, _ = self.invoke(["retention", "--video", "VVVVVVVVVVV", "--raw", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)[0],
                             {"elapsedVideoTimeRatio": 0.01, "audienceWatchRatio": 0.75,
                              "relativeRetentionPerformance": None, "audience": "organic"})
            code, out, _ = self.invoke(["retention", "--video", "VVVVVVVVVVV", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)[0],
                         {"구간": "0~10%", "audienceWatchRatio(평균)": 0.5,
                          "relativeRetentionPerformance(평균)": 0.5, "audience": "organic"})

    def test_raw_retention_has_seconds_with_duration_and_sparse_metrics(self):
        api, _ = self.analytics({
            "columnHeaders": [{"name": name} for name in (
                "elapsedVideoTimeRatio", "audienceWatchRatio", "relativeRetentionPerformance")],
            "rows": [[0.5, 0.75]],
        })
        api.videos.return_value.list.return_value.execute.return_value = {
            "items": [{"id": "VVVVVVVVVVV", "contentDetails": {"duration": "PT100S"}}]}
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["retention", "--video", "VVVVVVVVVVV", "--raw", "--json"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), [{"elapsedVideoTimeRatio": 0.5, "초": 50.0,
                                           "audienceWatchRatio": 0.75, "relativeRetentionPerformance": None,
                                           "audience": "organic"}])

    def test_raw_retention_keeps_points_when_duration_list_is_malformed(self):
        response = (["elapsedVideoTimeRatio", "audienceWatchRatio", "relativeRetentionPerformance"],
                    [[0.01, 0.5, None]])
        api = unittest.mock.Mock()
        api.videos.return_value.list.return_value.execute.return_value = {"items": None}
        with Patch(yt_stats, query=lambda *a, **k: response, build_service=lambda *a: api):
            code, out, err = self.invoke(["retention", "--video", "VVVVVVVVVVV", "--raw", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), [{"elapsedVideoTimeRatio": 0.01, "audienceWatchRatio": 0.5,
                                           "relativeRetentionPerformance": None, "audience": "organic"}])
        self.assertIn("영상 길이", err)

    def test_top_empty_response_is_valid_json_without_title_request(self):
        api, _ = self.analytics(analytics_response(TOP_COLUMNS))
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["top", "--json"])
        self.assertEqual((code, json.loads(out), err), (0, [], ""))
        api.videos.assert_not_called()

    def test_top_bad_title_payload_preserves_ranked_rows(self):
        for body in ({"items": None}, {"items": 2}, {"items": [{"id": [], "snippet": {"title": "name"}}]}):
            with self.subTest(body=body):
                api, _ = self.analytics(analytics_response(TOP_COLUMNS, rows=[["V", 17, 2, 70, 0]]))
                api.videos.return_value.list.return_value.execute.return_value = body
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, err = self.invoke(["top", "--json"])
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(out), [dict(zip(
                    ["video", "제목", *TOP_COLUMNS[1:]], ["V", "", 17, 2, 70, 0]))])
                self.assertIn("제목", err)

    def test_videos_invalid_channel_fields_stop_before_uploads(self):
        for body in ({"items": None}, {"items": [{}]}, {"items": [{"contentDetails": {
                "relatedPlaylists": {"uploads": ""}}}]}):
            with self.subTest(body=body):
                api = self.videos([])
                api.channels.return_value.list.return_value.execute.return_value = body
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, err = self.invoke(["videos", "--json"])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("오류 응답 꼴", err)
                api.playlistItems.assert_not_called()

    def videos(self, pages, videos=()):
        api = unittest.mock.Mock()
        api.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]}
        api.playlistItems.return_value.list.return_value.execute.side_effect = pages
        api.videos.return_value.list.return_value.execute.return_value = {"items": list(videos)}
        return api

    def video(self, identifier, **counts):
        return {"id": identifier, "snippet": {"title": "A", "publishedAt": "2026-11-01T00:00:00Z"},
                "statistics": counts}

    def upload(self, identifier):
        return {"contentDetails": {"videoId": identifier}}

    def test_video_counts_preserve_valid_metadata_and_zero(self):
        api = self.videos([{"items": [self.upload("V"), self.upload("W")]}], [
            self.video("V", viewCount=False, likeCount=None, commentCount="0"),
            self.video("W", viewCount=0.9, likeCount="8"),
        ])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, _ = self.invoke(["videos", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual([(r["id"], r["조회수"], r["좋아요"], r["댓글"]) for r in json.loads(out)],
                         [("V", None, None, 0), ("W", None, 8, None)])

    def test_video_bad_upload_shape_and_id_keep_other_rows(self):
        api = self.videos([{}])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["videos", "--json"])
        self.assertEqual((code, json.loads(out)), (1, []))
        self.assertIn("업로드", err)
        api = self.videos([{"items": [{"id": []}, self.upload(None), self.upload("V")]}], [self.video("V")])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, _ = self.invoke(["videos", "--json"])
        self.assertEqual((code, [r["id"] for r in json.loads(out)]), (1, ["V"]))
        self.assertEqual(api.videos.return_value.list.call_args.kwargs["id"], "V")

    def test_videos_report_missing_requested_detail_and_keep_rows(self):
        api = self.videos([{"items": [self.upload("V"), self.upload("W")]}], [self.video("V")])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["videos", "--json"])
        self.assertEqual((code, [r["id"] for r in json.loads(out)]), (1, ["V"]))
        self.assertIn("W", err)

    def test_video_repeated_cursor_stops_with_unique_partial_results(self):
        page = {"items": [self.upload("V")], "nextPageToken": "A"}
        api = self.videos([page, page, {"items": []}], [self.video("V")])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, _ = self.invoke(["videos", "--json"])
        self.assertEqual((code, [r["id"] for r in json.loads(out)]), (1, ["V"]))
        self.assertEqual(api.playlistItems.return_value.list.call_count, 2)
        self.assertEqual(api.videos.return_value.list.call_args.kwargs["id"], "V")

    def test_table_aligns_korean_headers_and_values(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            yt_stats.print_table(["제목", "좋아요", "댓글"], [["A", None, 9]])
        head, _, row = buf.getvalue().splitlines()
        self.assertEqual(len(head.split("댓글")[0].encode("euc-kr")), row.index("9"))

    def test_date_underflow_is_reported_without_calling_api(self):
        builder = unittest.mock.Mock()
        with Patch(yt_stats, build_service=builder):
            code, out, err = self.invoke(["daily", "--end", "0001-01-01", "--json"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("날짜", err)
        builder.assert_not_called()

    def test_pacific_summer_date_differs_from_standard_time(self):
        self.assertEqual(yt_stats.pacific_date("2026-07-01T07:30:00Z"), "2026-07-01")

    def test_sources_sends_limit_and_sort_to_analytics(self):
        api, request = self.analytics(analytics_response(["insightTrafficSourceDetail", "views"]))
        with Patch(yt_stats, build_service=lambda *a: api):
            code, _, _ = self.invoke(["sources", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(request.call_args.kwargs.get("maxResults"), 25)
        self.assertEqual(request.call_args.kwargs.get("sort"), "-views")


class R4YouTube(unittest.TestCase):
    invoke = RepairRegression.invoke
    analytics = RepairRegression.analytics
    videos = RepairRegression.videos
    video = RepairRegression.video
    upload = RepairRegression.upload

    def test_refresh_without_refresh_token_preserves_existing_file(self):
        import pathlib
        import tempfile
        from google.oauth2.credentials import Credentials

        old = Credentials("fixture", refresh_token="fixture-refresh", client_id="fixture-client",
                          client_secret="fixture-secret", expiry=real_dt.datetime(2000, 1, 1), scopes=yt_stats.SCOPES)

        def refresh(**kwargs):
            return types.SimpleNamespace(status=200, data=b'{"access_token":"fixture-next","refresh_token":null,"expires_in":3600}')

        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            path = pathlib.Path(directory) / "token.json"
            path.write_text(old.to_json(), encoding="utf-8")
            before = path.read_bytes()
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=__file__, TOKEN_PATH=str(path)), \
                 unittest.mock.patch("google.auth.transport.requests.Request", return_value=refresh):
                with self.assertRaisesRegex(yt_stats.ApiError, "갱신 토큰"):
                    yt_stats.get_credentials()
            self.assertTrue(path.read_bytes() == before)
            self.assertTrue(Credentials.from_authorized_user_file(path).refresh_token == old.refresh_token)

    def test_missing_required_analytics_columns(self):
        for argv, headers in ((["daily"], ["day"]), (["summary", "--by", "day"], ["views"])):
            with self.subTest(argv=argv):
                api, _ = self.analytics({"columnHeaders": [{"name": name} for name in headers]})
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, err = self.invoke([*argv, "--json"])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("columnHeaders", err)

    def test_top_bad_analytics_id_keeps_valid_ranking(self):
        api, _ = self.analytics(analytics_response(TOP_COLUMNS, rows=[
            [["wrong"], 18, 3, 60, 0], ["V", 17, 2, 70, 0]]))
        api.videos.return_value.list.return_value.execute.return_value = {"items": [self.video("V")]}
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["top", "--json"])
        self.assertEqual((code, [r["video"] for r in json.loads(out)]), (1, ["V"]))
        self.assertIn("영상 ID", err)
        self.assertEqual(api.videos.return_value.list.call_args.kwargs["id"], "V")

    def test_videos_excludes_duplicate_and_unrequested_details(self):
        api = self.videos([{"items": [self.upload("V"), self.upload("W")]}],
                          [self.video(v) for v in ("V", "V", "Z", "W")])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["videos", "--json"])
        self.assertEqual((code, [r["id"] for r in json.loads(out)]), (1, ["V", "W"]))
        self.assertIn("중복", err)
        self.assertIn("요청하지 않은", err)

    def test_raw_retention_does_not_use_wrong_video_or_missing_items(self):
        for body in ({}, {"items": [{"id": "W", "contentDetails": {"duration": "PT400S"}}]}):
            with self.subTest(body=body):
                api, _ = self.analytics({"columnHeaders": [{"name": "elapsedVideoTimeRatio"}],
                                         "rows": [[0.5]]})
                api.videos.return_value.list.return_value.execute.return_value = body
                with Patch(yt_stats, build_service=lambda *a: api):
                    code, out, err = self.invoke(["retention", "--video", "VVVVVVVVVVV", "--raw", "--json"])
                self.assertEqual(code, 1)
                self.assertNotIn("초", json.loads(out)[0])
                self.assertIn("영상 길이", err)

    def test_oauth_exchange_has_separate_http_timeout(self):
        from google_auth_oauthlib.flow import InstalledAppFlow
        from requests.exceptions import ReadTimeout

        session = unittest.mock.Mock()
        session.fetch_token.side_effect = ReadTimeout("synthetic exchange timeout")
        config = {"client_secret": "fixture", "token_uri": "https://example.invalid/token"}

        def make_flow(cls, *args):
            flow = cls(session, "installed", {"installed": config})
            flow.run_local_server = lambda **kw: flow.fetch_token(authorization_response="https://example.invalid/?code=fixture")
            return flow

        with Patch(yt_stats, SECRET_PATH=__file__, TOKEN_PATH=__file__ + ".missing"), \
             unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", classmethod(make_flow)), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(yt_stats.ApiError) as error:
                yt_stats.get_credentials()
        self.assertIn("토큰 교환 시간 초과", str(error.exception))
        self.assertEqual(session.fetch_token.call_args.kwargs["timeout"], 30)

    def test_explicit_empty_video_stops_before_api(self):
        api, request = self.analytics({"columnHeaders": [{"name": "views"}], "rows": [[840]]})
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["summary", "--video", "", "--json"])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--video", err)
        request.assert_not_called()

    def test_table_title_linebreak_keeps_one_row_and_json_is_unchanged(self):
        for as_json in (False, True):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                yt_stats.emit(["제목", "조회수"], [["first\r\nsecond", 3]], as_json)
            if as_json:
                self.assertEqual(json.loads(stdout.getvalue())[0]["제목"], "first\r\nsecond")
            else:
                self.assertEqual(len(stdout.getvalue().splitlines()), 3)
                self.assertIn("first second", stdout.getvalue().splitlines()[-1])

    def test_top_missing_title_reports_partial_success(self):
        api, _ = self.analytics(analytics_response(TOP_COLUMNS, rows=[
            ["A", 18, 3, 60, 0], ["B", 17, 2, 70, 0]]))
        api.videos.return_value.list.return_value.execute.return_value = {"items": [self.video("A")]}
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["top", "--json"])
        self.assertEqual((code, [r["제목"] for r in json.loads(out)]), (1, ["A", ""]))
        self.assertIn("제목", err)

    def test_hyphen_video_equals_form_reaches_analytics_and_is_documented(self):
        from pathlib import Path

        names = ("insightTrafficSourceType", "views", "estimatedMinutesWatched")
        api, request = self.analytics({"columnHeaders": [{"name": name} for name in names]})
        with Patch(yt_stats, build_service=lambda *a: api):
            code, _, _ = self.invoke(["traffic", "--video", "-wNyEUrxzFU", "--json"])
            self.assertEqual(code, 2)
            request.assert_not_called()
            code, _, _ = self.invoke(["traffic", "--video=-wNyEUrxzFU", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(request.call_args.kwargs["filters"], "video==-wNyEUrxzFU")
        for name in ("README.md", "README.ko.md"):
            contents = (Path(SRC) / name).read_text(encoding="utf-8")
            self.assertTrue("--video=-" in contents and "--video=YOUR_VIDEO_ID" in contents)
        self.assertIn("--video=-", self.invoke(["traffic", "--help"])[1])

    def test_device_partial_json_contract_is_documented(self):
        from pathlib import Path

        api, _ = self.analytics(http_error(403), {
            "columnHeaders": [{"name": name} for name in ("insightPlaybackLocationType", "views")],
            "rows": [["WATCH", 2]],
        })
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["device", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("오류", json.loads(out)["deviceType"])
        self.assertEqual(json.loads(out)["insightPlaybackLocationType"],
                         [{"insightPlaybackLocationType": "WATCH", "views": 2}])
        self.assertIn("403", err)
        for name in ("README.md", "README.ko.md"):
            self.assertIn('{"오류":', (Path(SRC) / name).read_text(encoding="utf-8"))
        self.assertIn('{"오류":', self.invoke(["device", "--help"])[1])

    def test_videos_normalizes_offset_to_utc_date(self):
        video = self.video("V")
        video["snippet"]["publishedAt"] = "2026-11-30T17:30:00-08:00"
        api = self.videos([{"items": [self.upload("V")]}], [video])
        with Patch(yt_stats, build_service=lambda *a: api):
            code, out, err = self.invoke(["videos", "--json"])
        self.assertEqual((code, json.loads(out)[0]["공개일"], err), (0, "2026-12-01", ""))



class R4RequestedFixes(unittest.TestCase):
    invoke = RepairRegression.invoke
    def test_empty_dates_and_multiple_video_ids(self):
        for flag in ("--start", "--end"):
            with self.subTest(flag=flag), unittest.mock.patch.object(yt_stats, "query", side_effect=AssertionError("API called")) as query:
                code, _, _ = self.invoke(["summary", flag, "", "--json"])
                self.assertEqual(code, 1)
                query.assert_not_called()
        for value in ("A,B", "A B", " A"):
            with self.subTest(value=value), unittest.mock.patch.object(yt_stats, "build_service", side_effect=AssertionError("API called")):
                code, _, _ = self.invoke(["traffic", "--video", value, "--json"])
                self.assertEqual(code, 2)

    def test_partial_cached_scope_requires_consent(self):
        import pathlib, tempfile
        from google.oauth2.credentials import Credentials
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            path = pathlib.Path(directory) / "fixture.json"
            path.write_text(Credentials("fixture", refresh_token="refresh", client_id="id", client_secret="secret", scopes=yt_stats.SCOPES[:1]).to_json(), encoding="utf-8")
            with Patch(yt_stats, SECRET_PATH=str(path), TOKEN_PATH=str(path)), unittest.mock.patch.object(Credentials, "refresh", side_effect=AssertionError("network forbidden")), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(yt_stats.ApiError, "동의"):
                    yt_stats.get_credentials()

    def test_partial_login_scope_does_not_save(self):
        import pathlib, tempfile
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        creds = Credentials("fixture", refresh_token="refresh", client_id="id", client_secret="secret", scopes=yt_stats.SCOPES, granted_scopes=yt_stats.SCOPES[:1])
        flow = unittest.mock.Mock()
        flow.run_local_server.return_value = creds
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            secret = pathlib.Path(directory) / "secret.json"
            secret.touch()
            target = pathlib.Path(directory) / "fixture.json"
            with Patch(yt_stats, SECRET_PATH=str(secret), TOKEN_PATH=str(target)), unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(yt_stats.ApiError, "동의"):
                    yt_stats.get_credentials()
            self.assertFalse(target.exists())

    def test_complete_grant_saved_and_partial_refresh_preserves_cache(self):
        import pathlib, tempfile
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        with tempfile.TemporaryDirectory(dir=SRC) as directory:
            secret = pathlib.Path(directory) / "secret.json"
            secret.touch()
            target = pathlib.Path(directory) / "fixture.json"
            full = Credentials("fixture", refresh_token="refresh", client_id="id", client_secret="secret", scopes=yt_stats.SCOPES, granted_scopes=yt_stats.SCOPES)
            flow = unittest.mock.Mock()
            flow.run_local_server.return_value = full
            replace = os.replace
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(secret), TOKEN_PATH=str(target)), \
                 unittest.mock.patch.object(os, "replace", wraps=replace) as moved, \
                 unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), \
                 contextlib.redirect_stderr(io.StringIO()):
                yt_stats.get_credentials()
                staged, saved = map(pathlib.Path, moved.call_args.args)
                self.assertEqual(staged.parent, target.parent)
                self.assertEqual(saved, target)
                self.assertEqual(set(json.loads(target.read_text(encoding="utf8"))["scopes"]), set(yt_stats.SCOPES))
                data = json.loads(target.read_text(encoding="utf8"))
                data["expiry"] = "2000-01-01T00:00:00Z"
                target.write_text(json.dumps(data), encoding="utf8")
                before = target.read_bytes()
                def refresh(creds, request):
                    creds._granted_scopes = yt_stats.SCOPES[:1]
                    creds.expiry = None
                with unittest.mock.patch.object(Credentials, "refresh", refresh):
                    with self.assertRaisesRegex(yt_stats.ApiError, "동의"):
                        yt_stats.get_credentials()
                self.assertEqual(target.read_bytes(), before)


class R5Regressions(unittest.TestCase):
    invoke = RepairRegression.invoke
    analytics = RepairRegression.analytics
    def test_scope_changed_at_real_token_exchange(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from google_auth_oauthlib.flow import InstalledAppFlow
        from requests import Request, Response
        from requests_oauthlib import OAuth2Session

        grants = (yt_stats.SCOPES[:1], yt_stats.SCOPES + ["https://example.invalid/extra"], yt_stats.SCOPES, None)
        for grant in grants:
            with self.subTest(grant=grant), TemporaryDirectory(dir=SRC) as directory:
                secret = Path(directory) / "oauth-fixture.json"
                token = Path(directory) / "saved-fixture.json"
                secret.write_text(json.dumps({"installed": {
                    "client_id": "fixture", "client_secret": "fixture",
                    "auth_uri": "https://example.invalid/auth", "token_uri": "https://example.invalid/token",
                }}), encoding="utf-8")
                response = Response()
                response.status_code = 200
                response.request = Request("POST", "https://example.invalid/token").prepare()
                payload = {"access_token": "fixture", "refresh_token": "fixture-refresh", "expires_in": 3600,
                           "token_type": "Bearer"}
                if grant is not None:
                    payload["scope"] = " ".join(grant)
                response._content = json.dumps(payload).encode()

                def login(flow, **kwargs):
                    flow.redirect_uri = "http://localhost/"
                    flow.fetch_token(code="fixture")
                    return flow.credentials

                http, _ = self.analytics(analytics_response(SUMMARY_METRICS, rows=[]))
                with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(secret), TOKEN_PATH=str(token),
                           build_service=lambda *a: (yt_stats.get_credentials(), http)[1]), \
                     unittest.mock.patch.object(InstalledAppFlow, "run_local_server", login), \
                     unittest.mock.patch.object(OAuth2Session, "request", return_value=response) as exchange, \
                     unittest.mock.patch.dict(os.environ):
                    os.environ.pop("OAUTHLIB_RELAX_TOKEN_SCOPE", None)
                    code, out, err = self.invoke(["summary", "--json"])
                exchange.assert_called_once()
                if grant == yt_stats.SCOPES[:1]:
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("필요한 권한", err)
                    self.assertIn("동의", err)
                    self.assertFalse(token.exists())
                else:
                    self.assertEqual(code, 0, err)
                    self.assertEqual(json.loads(out), [])
                    self.assertEqual(set(json.loads(token.read_bytes())["scopes"]), set(grant or yt_stats.SCOPES))

    def test_partial_and_unrecorded_caches_have_actionable_exit(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        for grant in (yt_stats.SCOPES[:1], None):
            with self.subTest(grant=grant), TemporaryDirectory(dir=SRC) as directory:
                path = Path(directory) / "fixture.json"
                creds = Credentials("fixture", refresh_token="refresh", client_id="id", client_secret="secret",
                                    scopes=grant, expiry=real_dt.datetime(2000, 1, 1))
                before = creds.to_json().encode()
                path.write_bytes(before)
                with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(path), TOKEN_PATH=str(path)), \
                     unittest.mock.patch.object(Credentials, "refresh", side_effect=AssertionError("refresh must not run")) as refresh, \
                     unittest.mock.patch.object(InstalledAppFlow, "run_local_server", side_effect=AssertionError("login must not run")) as login:
                    code, out, err = self.invoke(["summary", "--json"])
                self.assertEqual((code, out), (1, ""))
                self.assertIn("token.json", err)
                self.assertIn("이름", err)
                refresh.assert_not_called()
                login.assert_not_called()
                self.assertEqual(path.read_bytes(), before)

    def test_real_sdk_401_refresh_checks_scope_before_retry(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from google.oauth2.credentials import Credentials

        for grant in (yt_stats.SCOPES[:1], yt_stats.SCOPES, None):
            with self.subTest(grant=grant), TemporaryDirectory(dir=SRC) as directory:
                path = Path(directory) / "fixture.json"
                creds = Credentials("fake-old", refresh_token="fake-refresh", client_id="fixture", client_secret="fixture",
                                    scopes=yt_stats.SCOPES,
                                    expiry=real_dt.datetime.now(real_dt.timezone.utc).replace(tzinfo=None)
                                    + real_dt.timedelta(hours=1))
                before = creds.to_json().encode()
                path.write_bytes(before)
                calls = []

                def request(http, uri, method="GET", body=None, headers=None, **kwargs):
                    if uri == "https://oauth2.googleapis.com/token":
                        calls.append("refresh")
                        data = {"access_token": "fake-renewed", "expires_in": 3600}
                        if grant is not None:
                            data["scope"] = " ".join(grant)
                        return httplib2.Response({"status": "200"}), json.dumps(data).encode()
                    if uri.startswith("https://youtubeanalytics.googleapis.com/v2/reports?"):
                        if headers["authorization"] == "Bearer fake-old":
                            calls.append("initial")
                            return httplib2.Response({"status": "401"}), b'{}'
                        self.assertEqual(headers["authorization"], "Bearer fake-renewed")
                        calls.append("retry")
                        body = analytics_response(SUMMARY_METRICS, rows=[])
                        return httplib2.Response({"status": "200"}), json.dumps(body).encode()
                    self.fail("Unexpected HTTP request")

                with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(path), TOKEN_PATH=str(path)), \
                     unittest.mock.patch.object(httplib2.Http, "request", request):
                    code, out, err = self.invoke(["summary", "--json"])
                self.assertEqual(path.read_bytes(), before)
                if grant == yt_stats.SCOPES[:1]:
                    self.assertEqual(calls, ["initial", "refresh"])
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("필요한 권한", err)
                else:
                    self.assertEqual(calls, ["initial", "refresh", "retry"])
                    self.assertEqual((code, json.loads(out), err), (0, [], ""))

    def test_top_video_uses_supported_aggregate_and_existing_keys(self):
        vid = "abcdefghijk"
        metrics = ["views", "estimatedMinutesWatched", "averageViewPercentage", "subscribersGained"]
        for rows in ([[12, 3, 40, 1]], []):
            with self.subTest(rows=rows):
                analytics, query = self.analytics(analytics_response(metrics, rows=rows))
                video = {"id": vid, "snippet": {"title": "fixture title"}}
                data = unittest.mock.Mock()
                data.videos.return_value.list.return_value.execute.return_value = {"items": [video]}
                with Patch(yt_stats, build_service=lambda name, version: analytics if name == "youtubeAnalytics" else data):
                    code, out, err = self.invoke(["top", "--video=" + vid, "--json"])
                params = query.call_args.kwargs
                self.assertEqual(params["filters"], "video==" + vid)
                self.assertTrue({"dimensions", "sort", "maxResults"}.isdisjoint(params))
                self.assertEqual((code, err), (0, ""))
                expected = [{"video": vid, "제목": video["snippet"]["title"], **dict(zip(metrics, rows[0]))}] if rows else []
                self.assertEqual(json.loads(out), expected)

    def test_video_id_must_be_eleven_characters_at_cli_boundary(self):
        for video in ("x", "abcdefghij", "abcdefghijkl"):
            with self.subTest(video=video), unittest.mock.patch.object(yt_stats, "build_service") as build:
                code, out, err = self.invoke(["summary", "--video=" + video, "--json"])
                self.assertEqual((code, out), (2, ""))
                self.assertIn("11", err)
                build.assert_not_called()

    def test_dates_require_the_documented_calendar_format(self):
        for flag in ("--start", "--end"):
            for value in ("20261120", "2026-W46-1"):
                with self.subTest(flag=flag, value=value), unittest.mock.patch.object(
                    yt_stats, "query", return_value=([], [])
                ) as query:
                    code, out, err = self.invoke(["summary", flag, value, "--json"])
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("YYYY-MM-DD", err)
                    query.assert_not_called()


class R6DisplayTests(unittest.TestCase):
    def test_skin_tone_emoji_width(self):
        self.assertEqual(yt_stats.display_width("👍🏽"), 2)
        self.assertEqual(yt_stats.display_width("ABCD"), 4)

    def test_combined_emoji_keeps_numeric_column_aligned(self):
        for title in ("❤️", "👩‍💻", "👩🏽‍💻", "❤️‍🔥"):
            with self.subTest(title=title), contextlib.redirect_stdout(io.StringIO()) as out:
                yt_stats.print_table(["name", "views"], [[title, 7], ["abcd", 8]])
                self.assertEqual(out.getvalue().splitlines()[2:], [f"{title}    7", "abcd  8"])
        self.assertEqual(yt_stats.display_width("A\u200dB"), 2)

    def test_install_minimum_oauthlib(self):
        from pathlib import Path
        from importlib import metadata
        import re

        lines = (Path(SRC) / "requirements.txt").read_text(encoding="utf-8").splitlines()
        active = [line.partition("#")[0].strip() for line in lines]
        declared = [line for line in active if re.match(r"^google[-_.]auth[-_.]oauthlib\b", line, re.I)]
        self.assertEqual(len(declared), 1, declared)
        minimum = re.fullmatch(r"google[-_.]auth[-_.]oauthlib\s*>=\s*(\d+)\.(\d+)\.(\d+)", declared[0], re.I)
        self.assertIsNotNone(minimum, declared[0])
        minimum = tuple(map(int, minimum.groups()))
        self.assertGreaterEqual(minimum, (1, 5, 0))

        installed = metadata.version("google-auth-oauthlib")
        release = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:\.post\d+)?(?:\+[a-z0-9.]+)?", installed)
        self.assertIsNotNone(release, installed)
        self.assertGreaterEqual(tuple(map(int, release.groups())), minimum, installed)


class R6RefreshTests(unittest.TestCase):
    def test_testing_setup_distinguishes_transport_from_expired_grant(self):
        from pathlib import Path
        for name, transport, grant in (
            ("README.md", "connection or times out", "revoked or expired"),
            ("README.ko.md", "연결이 끊기거나 시간이 초과", "폐기됐거나 만료"),
        ):
            with self.subTest(name=name):
                readme = (Path(SRC) / name).read_text(encoding="utf-8")
                sentences = readme.splitlines()[18].split(". ")
                self.assertTrue(any(transport in sentence and ("retry" in sentence or "다시 실행" in sentence) for sentence in sentences))
                self.assertTrue(any(grant in sentence and ("Sign in again" in sentence or "다시 로그인" in sentence) for sentence in sentences))

    def test_startup_transport_failure_does_not_log_in(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from google.oauth2.credentials import Credentials
        from google.auth.exceptions import TransportError
        from google_auth_oauthlib.flow import InstalledAppFlow
        with TemporaryDirectory(dir=SRC) as directory:
            path = Path(directory) / "fixture.json"
            creds = Credentials("fixture", refresh_token="refresh", client_id="id", client_secret="secret", scopes=yt_stats.SCOPES, expiry=real_dt.datetime(2000, 1, 1))
            path.write_text(creds.to_json(), encoding="utf-8")
            before = path.read_bytes()
            with Patch(yt_stats, CONF_DIR=directory, SECRET_PATH=str(path), TOKEN_PATH=str(path)), \
                 unittest.mock.patch.object(Credentials, "refresh", side_effect=TransportError("offline")), \
                 unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file") as login:
                with self.assertRaisesRegex(yt_stats.ApiError, "연결"):
                    yt_stats.get_credentials()
                login.assert_not_called()
            self.assertEqual(path.read_bytes(), before)

    def test_request_invalid_grant_reports_recovery(self):
        from google.auth.exceptions import RefreshError
        creds = unittest.mock.Mock()
        creds.scopes = yt_stats.SCOPES
        creds.granted_scopes = None
        creds.refresh.side_effect = RefreshError("invalid_grant: revoked")
        with unittest.mock.patch.object(yt_stats, "get_credentials", return_value=creds), \
             unittest.mock.patch("googleapiclient.discovery.build"):
            yt_stats.build_service("youtubeAnalytics", "v2")
            with self.assertRaisesRegex(yt_stats.ApiError, "token.json"):
                creds.refresh(None)


class R6DeviceTests(unittest.TestCase):
    def test_login_failure_is_not_repeated_for_second_report(self):
        with unittest.mock.patch.object(yt_stats, "build_service", side_effect=yt_stats.ApiError("로그인 시간 초과")) as build:
            with contextlib.redirect_stderr(io.StringIO()):
                out, code = run_main(yt_stats, ["device", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(build.call_count, 1)
        self.assertIn("오류", json.loads(out)["deviceType"])
        self.assertIn("오류", json.loads(out)["insightPlaybackLocationType"])


class R9Tests(unittest.TestCase):
    def test_login_requests_consent(self):
        from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
        flow = unittest.mock.Mock(); flow.run_local_server.side_effect = WSGITimeoutError("fixture")
        with Patch(yt_stats, SECRET_PATH=__file__, TOKEN_PATH=__file__ + ".missing"), unittest.mock.patch.object(InstalledAppFlow, "from_client_secrets_file", return_value=flow), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(yt_stats.ApiError): yt_stats.get_credentials()
        self.assertEqual(flow.run_local_server.call_args.kwargs.get("prompt"), "consent")

    def api(self, first_page_failure=False):
        api = unittest.mock.Mock()
        api.channels.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "U"}}}]}
        if first_page_failure:
            api.playlistItems.return_value.list.return_value.execute.side_effect = http_error(503)
        else:
            api.playlistItems.return_value.list.return_value.execute.return_value = {"items": [{"contentDetails": {"videoId": str(i)}} for i in range(101)]}
            api.videos.return_value.list.return_value.execute.side_effect = http_error(429)
        return api

    def invoke(self, api):
        err = io.StringIO()
        with Patch(yt_stats, service=lambda *a: api), contextlib.redirect_stderr(err): out, code = run_main(yt_stats, ["videos", "--json"])
        return code, out, err.getvalue()

    def test_429_stops_remaining_batches(self):
        api = self.api(); code, out, err = self.invoke(api)
        self.assertEqual((code, json.loads(out)), (1, []))
        self.assertEqual(api.videos.return_value.list.call_count, 1)
        self.assertIn("한도", err)

    @staticmethod
    def rate_error(status, reason):
        return HttpError(httplib2.Response({"status": str(status)}),
                         json.dumps({"error": {"errors": [{"reason": reason}]}}).encode())

    @staticmethod
    def detail(i):
        return {"id": str(i), "snippet": {"title": "video %d" % i, "publishedAt": "2026-10-12T00:00:00Z"},
                "statistics": {"viewCount": str(i + 1), "likeCount": str(i + 2), "commentCount": str(i + 3)}}

    @staticmethod
    def expected_details(ids):
        return [{"id": str(i), "제목": "video %d" % i, "공개일": "2026-10-12",
                 "조회수": i + 1, "좋아요": i + 2, "댓글": i + 3} for i in ids]

    def test_speed_limits_stop_and_preserve_prior_successful_batch(self):
        for status, reason in ((429, None), (403, "rateLimitExceeded"), (403, "userRateLimitExceeded")):
            with self.subTest(status=status, reason=reason):
                api = self.api()
                details = api.videos.return_value.list
                details.return_value.execute.side_effect = [
                    {"items": [self.detail(i) for i in range(50)]},
                    self.rate_error(status, reason),
                    {"items": [self.detail(100)]},
                ]
                code, out, err = self.invoke(api)
                self.assertEqual(code, 1)
                self.assertEqual(details.call_count, 2)
                self.assertEqual(json.loads(out), self.expected_details(range(50)))
                self.assertIn("그 뒤 영상도 빠짐", err)

    def test_list_speed_limits_skip_details_even_with_collected_ids(self):
        pages = [
            {"items": [{"contentDetails": {"videoId": str(i)}} for i in range(start, start + 50)],
             "nextPageToken": str(start + 50)} for start in (0, 50)
        ]
        for status, reason in ((429, None), (403, "rateLimitExceeded"), (403, "userRateLimitExceeded")):
            with self.subTest(status=status, reason=reason):
                api = self.api()
                listing = api.playlistItems.return_value.list
                listing.return_value.execute.side_effect = [*pages, self.rate_error(status, reason)]
                details = api.videos.return_value.list
                details.return_value.execute.side_effect = [
                    {"items": [self.detail(i) for i in range(start, start + 50)]} for start in (0, 50)
                ]
                code, out, err = self.invoke(api)
                self.assertEqual(code, 1)
                self.assertEqual(listing.call_count, 3)
                details.assert_not_called()
                self.assertEqual(json.loads(out), [])
                self.assertIn("요청 속도 한도", err)
                self.assertIn("업로드 목록 다음 쪽", err)

    def test_ordinary_list_and_detail_failures_still_use_collected_ids(self):
        api = self.api()
        listing = api.playlistItems.return_value.list
        listing.return_value.execute.side_effect = [
            {"items": [{"contentDetails": {"videoId": str(i)}} for i in range(50)], "nextPageToken": "next"},
            {"items": [{"contentDetails": {"videoId": str(i)}} for i in range(50, 52)], "nextPageToken": "more"},
            http_error(503),
        ]
        details = api.videos.return_value.list
        details.return_value.execute.side_effect = [http_error(503), {"items": [self.detail(50), self.detail(51)]}]
        code, out, err = self.invoke(api)
        self.assertEqual(code, 1)
        self.assertEqual((listing.call_count, details.call_count), (3, 2))
        self.assertEqual([call.kwargs["pageToken"] for call in listing.call_args_list], [None, "next", "more"])
        self.assertEqual([call.kwargs["id"] for call in details.call_args_list],
                         [",".join(map(str, range(50))), "50,51"])
        self.assertEqual(json.loads(out), self.expected_details([50, 51]))
        self.assertEqual(err.count("오류 503"), 2)

    def test_first_page_failure_is_not_later_page(self):
        code, out, err = self.invoke(self.api(True))
        self.assertEqual((code, json.loads(out)), (1, []))
        self.assertIn("업로드 목록을 받지 못함", err)
        self.assertNotIn("다음 쪽", err)

    def test_readme_recovery_is_paired_by_cause(self):
        from pathlib import Path
        for name, connection, retry, revoked, login in [("README.md", "connection or times out", "retry", "revoked or expired", "Sign in again"), ("README.ko.md", "연결이 끊기거나 시간이 초과", "명령을 다시 실행", "폐기됐거나 만료", "다시 로그인")]:
            text = (Path(SRC)/name).read_text(encoding="utf-8").splitlines()[18]
            for cause, action, wrong in [(connection, retry, login), (revoked, login, retry)]:
                def check(document):
                    sentence = next(x for x in document.split(". ") if cause in x)
                    self.assertIn(action, sentence)
                    self.assertNotIn(wrong, sentence)
                check(text)
                mutated = text.replace(action, "ACTION_MARKER").replace(wrong, action).replace("ACTION_MARKER", wrong)
                with self.assertRaises(AssertionError): check(mutated)
