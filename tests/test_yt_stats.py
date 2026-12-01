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
            return run_main(yt_stats, ["retention", "--video", "X", "--json"] + list(extra))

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
        seen, out, code = self.capture(["retention", "--video", "X"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["filters"], "audienceType==ORGANIC")
        self.assertIn("자연 유입", out.splitlines()[0])

    def test_all_has_no_audience_filter(self):
        seen, out, code = self.capture(["retention", "--video", "X", "--audience", "all", "--json"])
        self.assertEqual(code, 0)
        self.assertIsNone(seen["filters"])
        self.assertEqual(json.loads(out)[0]["audience"], "all")

    def test_json_rows_name_audience(self):
        _, out, _ = self.capture(["retention", "--video", "X", "--json"])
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
            out, code = run_main(yt_stats, ["daily", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("오류 400", out)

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




class AnalyticsCli(unittest.TestCase):
    def test_summary_parses_args_and_response(self):
        api = unittest.mock.Mock()
        request = api.reports.return_value.query
        request.return_value.execute.return_value = {
            "columnHeaders": [{"name": "day"}, {"name": "views"}],
            "rows": [["2025-01-03", 12]],
        }
        argv = ["summary", "--by", "day", "--start", "2025-01-01",
                "--end", "2025-01-03", "--video", "VIDEO_ID", "--json"]
        with Patch(yt_stats, build_service=lambda *args: api):
            out, code = run_main(yt_stats, argv)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [{"day": "2025-01-03", "views": 12}])
        params = request.call_args.kwargs
        self.assertEqual(params["ids"], "channel==MINE")
        self.assertEqual(params["dimensions"], "day")
        self.assertEqual(params["filters"], "video==VIDEO_ID")
        self.assertEqual((params["startDate"], params["endDate"]), ("2025-01-01", "2025-01-03"))

    def test_invalid_dates_stop_before_api(self):
        builder = unittest.mock.Mock()
        with Patch(yt_stats, build_service=builder):
            _, code = run_main(yt_stats, ["summary", "--start", "2025-01-04", "--end", "2025-01-03"])
        self.assertEqual(code, 1)
        builder.assert_not_called()
