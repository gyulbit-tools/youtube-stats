"""YouTube 채널 통계 도구 (Data API v3 + Analytics API). 읽기 전용 범위만 쓴다."""
import argparse
import datetime as dt
import json
import os
import sys

SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]
CONF_DIR = os.environ.get("YOUTUBE_STATS_CONFIG_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.config"), "youtube-stats"
)
SECRET_PATH = os.path.join(CONF_DIR, "client_secret.json")
TOKEN_PATH = os.path.join(CONF_DIR, "token.json")
SECRET_MISSING_MSG = "설정 폴더에 client_secret.json이 없어요. README의 OAuth 준비 단계를 확인해요."


def die(msg):
    print(msg)
    sys.exit(1)


def pacific_date(published_at):
    """Data API publishedAt(UTC, RFC3339 문자열) 또는 시간대가 있는 datetime을 미국 태평양 날짜(YYYY-MM-DD)로 바꾼다.

    Analytics 보고서의 날짜는 태평양 시간 기준이라 UTC 앞 10자로 시작일을 잡으면
    공개 첫날이 빠질 수 있다. 플랫폼의 시간대 데이터에 의존하지 않고 미국 서머타임 규칙
    (2007년부터: 3월 둘째 일요일 02:00 ~ 11월 첫째 일요일 02:00 현지)을 직접 쓴다.
    """
    if isinstance(published_at, str):
        published_at = dt.datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    t = published_at.astimezone(dt.timezone.utc)

    def nth_sunday(month, n):
        d = dt.date(t.year, month, 1)
        d += dt.timedelta(days=(6 - d.weekday()) % 7)
        return d + dt.timedelta(weeks=n - 1)

    dst_start = dt.datetime.combine(nth_sunday(3, 2), dt.time(10), dt.timezone.utc)  # 02:00 PST
    dst_end = dt.datetime.combine(nth_sunday(11, 1), dt.time(9), dt.timezone.utc)  # 02:00 PDT
    offset = -7 if dst_start <= t < dst_end else -8
    return (t + dt.timedelta(hours=offset)).date().isoformat()


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


def default_end():
    """기본 종료일: Analytics 날짜(태평양) 기준 어제. 다른 시간대의 로컬 날짜를 쓰면 진행 중인 태평양 날짜가 포함될 수 있다."""
    today = dt.date.fromisoformat(pacific_date(utc_now()))
    return (today - dt.timedelta(days=1)).isoformat()


def parse_duration(s):
    """Data API contentDetails.duration(ISO 8601, 예: PT2M54S, P1DT1H0M0S)을 초로. 못 읽거나 0초(P0D)면 None(모름).

    P0D는 처리 중이거나 라이브인 영상이 주는 값이라 실제 길이가 아니다. 영상 길이를 읽는 명령에서 공통으로 쓴다.
    """
    import re

    if not isinstance(s, str):  # 빠졌거나 문자열이 아닌 값(응답 꼴 이상)은 그 영상만 모름
        return None
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", s)
    if not m:
        return None
    d, h, mi, sec = (int(x) if x else 0 for x in m.groups())
    total = d * 86400 + h * 3600 + mi * 60 + sec
    return total or None


def duration_of(item):
    """Data API videos 항목의 길이(초). contentDetails나 duration이 빠졌거나 못 읽으면 None(그 영상만 모름)."""
    return parse_duration(((item or {}).get("contentDetails") or {}).get("duration"))


class ApiError(Exception):
    """API 요청 하나의 실패를 한 줄 문구로 바꾼 것. status는 HTTP 상태코드(HTTP 오류가 아니면 None)."""

    def __init__(self, text, status=None):
        super().__init__(text)
        self.status = status


def status_of(e):
    """HttpError나 ApiError의 HTTP 상태코드, 없으면 None."""
    if isinstance(e, ApiError):
        return e.status
    return getattr(getattr(e, "resp", None), "status", None)


def error_text(e):
    """API 요청 예외 한 줄. HTTP 오류는 「오류 상태코드: 문구」, 그 밖(시간 초과, 연결 끊김 등)은 「오류 예외 이름: 문구」."""
    if isinstance(e, ApiError):
        return str(e)
    status = status_of(e)
    detail = e._get_reason() if status is not None and hasattr(e, "_get_reason") else str(e)
    return "오류 %s: %s" % (status if status is not None else type(e).__name__, " ".join(str(detail).split()))


def execute(make):
    """API 요청 하나. make는 인자 없이 googleapiclient 요청 객체를 돌려주는 함수(lambda)다.

    만들기(서비스 생성, 인자 검사), 보내기, 본문 검사(dict가 아니면 실패)를 한 guard 안에서 하고, 어느 단계의 실패든
    예외 종류와 상관없이 ApiError로 바꿔 올린다. 요청 객체를 미리 만들어 넘기면 만들기 실패가 guard 밖에서 터진다.
    """
    try:
        body = make().execute()
    except Exception as e:  # noqa: BLE001  요청 실패는 종류와 상관없이 한 꼴로 남긴다
        raise ApiError(error_text(e), status_of(e)) from e
    if not isinstance(body, dict):
        raise ApiError("오류 응답 꼴: 본문이 dict가 아님(%s)" % type(body).__name__)
    return body


def call(make, what, errors=None):
    """API 요청 하나(make는 execute와 같다). (응답, None) 또는 (None, 「오류 …: 문구 (what)」). 예외를 올리지 않는다.

    errors(그 실행의 오류 목록 하나)를 주면 실패 문구를 덧붙인다. 부르는 쪽은 받은 것을 계속 모으고, 끝에서 받은 것을 쓰고
    main에서 알린다. 성공한 다른 요청이 있어도 이 실패는 지우지 않는다.
    """
    try:
        return execute(make), None
    except ApiError as e:
        msg = "%s (%s)" % (e, what) if what else str(e)
        if errors is not None:
            errors.append(msg)
        return None, msg


def service(name, version):
    """build_service와 같고, 생성 실패(로그인 흐름 실패, token.json 쓰기 실패, build 실패 등)를 ApiError로 바꾼다. 주 요청 앞의 생성에 쓴다.
    토큰 갱신 실패는 대화형 로그인으로 넘어가므로 여기까지 오지 않는다."""
    try:
        return build_service(name, version)
    except Exception as e:  # noqa: BLE001
        raise ApiError(error_text(e), status_of(e)) from e


def parse_items(items, parse, what, errors):
    """응답 항목마다 parse(항목)을 guard 안에서 부른다. [(항목, parse 결과)]와 {항목 ID: 오류 문구}를 돌려준다.

    꼴이 어긋난 항목(필수 필드가 없거나 타입이 다름)만 「오류 응답 꼴: …」 실패로 errors에 남기고 나머지를 계속한다.
    API가 빼고 줄 수 있다고 알려진 선택 필드(길이, 조회수, 구독자 수, 설명)는 parse 안에서 None(모름)으로 읽는다.
    """
    good, bad = [], {}
    for i, item in enumerate(items or []):
        key = item.get("id", "#%d" % i) if isinstance(item, dict) else "#%d" % i
        try:
            good.append((item, parse(item)))
        except Exception as e:  # noqa: BLE001  한 항목의 꼴 이상으로 나머지를 잃지 않는다
            msg = "오류 응답 꼴: %s %s (%s %s)" % (type(e).__name__, " ".join(str(e).split()), what, key)
            bad[key] = msg
            errors.append(msg)
    return good, bad


def table(body):
    """Analytics 응답 본문을 (머리 이름 목록, 행 목록)으로. rows가 없으면 빈 목록(그 기간에 행이 없음),
    머리 항목의 꼴이 어긋나면 그 이름만 None이다."""
    heads = [h.get("name") if isinstance(h, dict) else None for h in body.get("columnHeaders") or []]
    rows = body.get("rows") or []
    return heads, rows if isinstance(rows, list) else []


def get_credentials():
    if not os.path.exists(SECRET_PATH):
        die(SECRET_MISSING_MSG)
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    if os.path.exists(TOKEN_PATH):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        except Exception:
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            creds = None
    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(SECRET_PATH, SCOPES)
        creds = flow.run_local_server(port=0)
    os.makedirs(CONF_DIR, exist_ok=True)
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    return creds


def build_service(name, version):
    from googleapiclient.discovery import build

    return build(name, version, credentials=get_credentials(), cache_discovery=False)


def print_table(headers, rows):
    cells = [[("" if c is None else str(c)) for c in r] for r in rows]
    widths = [len(h) for h in headers]
    for r in cells:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], len(c))
    line = lambda r: "  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip()
    print(line(headers))
    print(line(["-" * w for w in widths]))
    for r in cells:
        print(line(r))


def emit(headers, rows, as_json):
    if as_json:
        print(json.dumps([dict(zip(headers, r)) for r in rows], ensure_ascii=False, indent=2))
    else:
        print_table(headers, rows)


def cmd_videos(args):
    yt = service("youtube", "v3")
    ch = execute(lambda: yt.channels().list(part="contentDetails", mine=True))  # 주 요청: 실패하면 safe()가 한 줄
    items = ch.get("items", [])
    if not items:
        die("내 채널을 찾지 못했어요")
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    # 그 뒤 요청과 항목 읽기는 실패해도 받은 영상까지 내고, 오류는 main()이 끝에 낸다(종료 1)
    ids, token = [], None
    while True:
        r, err = call(lambda: yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                                      pageToken=token),
                      "업로드 목록 다음 쪽, 그 뒤 영상 빠짐", args.errors)
        if err:
            break
        ids += [vid for _, vid in parse_items(r.get("items", []), lambda i: i["contentDetails"]["videoId"],
                                              "업로드 목록 항목", args.errors)[0]]
        token = r.get("nextPageToken")
        if not token:
            break

    def row(v):
        s, st = v["snippet"], v.get("statistics") or {}
        # Data API는 수치를 문자열로 준다. 비공개로 숨긴 수치는 키가 없으므로 None(빈칸)으로 둔다.
        count = lambda k: int(st[k]) if k in st else None
        return [v["id"], s["title"], s["publishedAt"][:10], count("viewCount"), count("likeCount"), count("commentCount")]

    rows = []
    for i in range(0, len(ids), 50):
        r, err = call(lambda: yt.videos().list(part="snippet,statistics", id=",".join(ids[i:i + 50])),
                      "영상 %d~%d번 통계, 그 영상들 빠짐" % (i + 1, min(i + 50, len(ids))), args.errors)
        if err:
            continue
        rows += [x for _, x in parse_items(r.get("items", []), row, "영상 통계", args.errors)[0]]
    emit(["id", "제목", "공개일", "조회수", "좋아요", "댓글"], rows, args.json)


def query(args, metrics, dimensions=None, sort=None, filters=None, max_results=None):
    """주 요청 하나. 서비스 생성부터 본문 검사까지 실패하면 ApiError."""
    kw = dict(ids="channel==MINE", startDate=args.start, endDate=args.end, metrics=metrics)
    if dimensions:
        kw["dimensions"] = dimensions
    if sort:
        kw["sort"] = sort
    if max_results:
        kw["maxResults"] = max_results
    fl = [filters] if filters else []
    if getattr(args, "video", None):
        fl.insert(0, "video==" + args.video)
    if fl:
        kw["filters"] = ";".join(fl)
    return table(execute(lambda: build_service("youtubeAnalytics", "v2").reports().query(**kw)))


def cmd_summary(args):
    metrics = ("views,estimatedMinutesWatched,averageViewDuration,"
               "averageViewPercentage,subscribersGained,subscribersLost")
    headers, rows = query(args, metrics, "day" if args.by == "day" else None,
                          "day" if args.by == "day" else None)
    emit(headers, rows, args.json)


def cmd_traffic(args):
    headers, rows = query(args, "views,estimatedMinutesWatched",
                          "insightTrafficSourceType", "-views")
    emit(headers, rows, args.json)


def api_errors():
    """주 요청 실패로 잡는 예외: ApiError(execute가 바꾼 것)와 HttpError(시험이 query를 바꿔 직접 올리는 것)."""
    from googleapiclient.errors import HttpError

    return (ApiError, HttpError)


def cmd_reach(args):
    try:
        headers, rows = query(args, "videoThumbnailImpressions,videoThumbnailImpressionsClickRate")
    except api_errors() as e:
        if status_of(e) == 400:
            die("%s (API에서 노출 지표를 못 받음)" % error_text(e))
        raise  # 그 밖의 오류는 main의 safe()가 한 줄로 낸다
    emit(headers, rows, args.json)


def safe(fn):
    """주 요청의 API 오류는 「오류 상태코드: 문구」 한 줄만 보여 주고 False를 돌려준다(main이 종료 코드 1로 끝낸다).
    API 오류가 아닌 예외(프로그램 결함)는 잡지 않는다."""
    try:
        fn()
    except api_errors() as e:
        print(error_text(e))
        return False
    return True


def cmd_daily(args):
    headers, rows = query(args, "views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
                          "day", "day")
    emit(headers, rows, args.json)


# retention은 기본값 organic으로 자연 유입 곡선을 요청한다.
# all은 audienceType 필터를 빼서 광고 시청까지 든 곡선을 받는다.
AUDIENCE_FILTERS = {"organic": "audienceType==ORGANIC", "all": None}
AUDIENCE_LABELS = {
    "organic": "자연 유입만(audienceType==ORGANIC, 광고 시청 제외)",
    "all": "전체 시청(광고 시청 포함, audienceType 필터 없음)",
}


def bucket_index(ratio):
    """elapsedVideoTimeRatio(0.01~1.00)를 10% 구간 번호 0~9로. 0.01~0.10이 0, 0.91~1.00이 9."""
    k = int(round(ratio * 100))
    return min(max(k - 1, 0) // 10, 9)


def cmd_retention(args):
    if not args.video:
        die("--video가 필요해요")
    audience = getattr(args, "audience", "organic")
    headers, rows = query(args, "audienceWatchRatio,relativeRetentionPerformance",
                          "elapsedVideoTimeRatio", "elapsedVideoTimeRatio",
                          filters=AUDIENCE_FILTERS[audience])

    def show(h, r):  # 시청 집단을 출력에 붙인다(JSON은 행마다 audience 키, 표는 머리 한 줄)
        if args.json:
            emit(h + ["audience"], [list(x) + [audience] for x in r], True)
        else:
            print("시청 집단: %s" % AUDIENCE_LABELS[audience])
            emit(h, r, False)

    if getattr(args, "raw", False):
        # 영상 길이는 초 열을 붙이는 보조 조회다. 실패해도 받은 곡선은 내고, 오류는 main()이 끝에 낸다(종료 1).
        # 영상을 못 찾거나 길이 필드가 없거나 0(P0D)이면 모름이라 초 열 없이 낸다(오류 아님).
        r, _ = call(lambda: build_service("youtube", "v3").videos().list(part="contentDetails", id=args.video),
                    "영상 길이 조회 실패, 초 열 없음", args.errors)
        got = parse_items((r or {}).get("items", [])[:1], duration_of, "영상 길이", args.errors)[0]
        dur = got[0][1] if got else None
        if dur:
            out = [[r[0], round(r[0] * dur, 2), r[1], r[2]] for r in rows]
            show(["elapsedVideoTimeRatio", "초", "audienceWatchRatio", "relativeRetentionPerformance"], out)
        else:
            show(["elapsedVideoTimeRatio", "audienceWatchRatio", "relativeRetentionPerformance"], rows)
        return
    buckets = {}
    for r in rows:
        buckets.setdefault(bucket_index(r[0]), []).append(r)
    out = []
    for b in sorted(buckets):
        g = buckets[b]
        out.append(["%d~%d%%" % (b * 10, b * 10 + 10),
                    round(sum(x[1] for x in g) / len(g), 4),
                    round(sum(x[2] for x in g) / len(g), 4)])
    show(["구간", "audienceWatchRatio(평균)", "relativeRetentionPerformance(평균)"], out)


def cmd_audience(args):
    headers, rows = query(args, "viewerPercentage", "ageGroup,gender", "-viewerPercentage")
    emit(headers, rows, args.json)


def cmd_geo(args):
    headers, rows = query(args, "views,estimatedMinutesWatched", "country", "-views", max_results=10)
    emit(headers, rows, args.json)


def cmd_device(args):
    """두 보고서를 차례로 받는다. --json이면 {차원: 행 목록 또는 {"오류": 문구}} 하나로 낸다.
    한쪽이라도 실패하면(예외 종류와 상관없이) 받은 것은 내고, 오류는 main()이 끝에 낸다(종료 1)."""
    out = {}
    for dim in ("deviceType", "insightPlaybackLocationType"):
        try:
            headers, rows = query(args, "views", dim, "-views")
        except api_errors() as e:
            msg = error_text(e)
            args.errors.append("%s (%s 보고서)" % (msg, dim))
            if args.json:
                out[dim] = {"오류": msg}
            else:
                print("[%s]" % dim)
                print("받지 못함(아래 오류)")
            continue
        if args.json:
            out[dim] = [dict(zip(headers, r)) for r in rows]
        else:
            print("[%s]" % dim)
            print_table(headers, rows)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))


SOURCES_LIMIT = 25


def cmd_sources(args):
    headers, rows = query(args, "views", "insightTrafficSourceDetail", "-views",
                          filters="insightTrafficSourceType==" + args.type, max_results=SOURCES_LIMIT)
    emit(headers, rows, args.json)
    if not args.json and len(rows) >= SOURCES_LIMIT:
        print("(조회수 상위 %d개까지만 받았어요. 이 행들의 합은 그 유입 유형 전체보다 작을 수 있어요. 전체는 traffic으로 봐요)"
              % SOURCES_LIMIT)


def cmd_subs(args):
    headers, rows = query(args, "views,averageViewDuration", "subscribedStatus")
    emit(headers, rows, args.json)


def cmd_top(args):
    headers, rows = query(args, "views,estimatedMinutesWatched,averageViewPercentage,subscribersGained",
                          "video", "-views", max_results=15)
    titles = {}
    ids = [r[0] for r in rows]
    if ids:
        # 제목은 보조 조회다. 실패해도 받은 통계 행은 제목 빈칸으로 내고, 오류는 main()이 끝에 낸다(종료 1)
        r, _ = call(lambda: build_service("youtube", "v3").videos().list(part="snippet", id=",".join(ids)),
                    "제목 조회 실패, 제목 빈칸", args.errors)
        titles = dict(t for _, t in parse_items((r or {}).get("items", []), lambda v: (v["id"], v["snippet"]["title"]),
                                                "제목", args.errors)[0])
    rows = [[r[0], titles.get(r[0], "")] + r[1:] for r in rows]
    emit([headers[0], "제목"] + headers[1:], rows, args.json)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="YouTube 채널 통계 (읽기 전용 / read-only)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, ranged=True):
        sp.add_argument("--json", action="store_true", help="JSON으로 출력")
        if ranged:
            # 기본값은 인자를 읽은 뒤 정한다. 시작일이 지정한 --end를 따라가야 해서다.
            sp.add_argument("--start", help="시작일 YYYY-MM-DD (기본 end-27일, 28일 기간)")
            sp.add_argument("--end", help="종료일 YYYY-MM-DD (기본 태평양 기준 어제, Analytics 날짜와 같은 기준)")
            sp.add_argument("--video", help="영상 ID로 좁히기")

    common(sub.add_parser("videos", help="업로드 영상 목록"), ranged=False)
    sp = sub.add_parser("summary", help="기간 요약")
    common(sp)
    sp.add_argument("--by", choices=["day"], help="day면 날짜별")
    common(sub.add_parser("traffic", help="유입 경로"))
    common(sub.add_parser("reach", help="노출수와 노출 클릭률"))

    common(sub.add_parser("daily", help="날짜별 조회·시청시간·구독"))
    sp = sub.add_parser("retention", help="시청 유지율(10%% 구간, --video 필수, 기본은 자연 유입만)")
    common(sp)
    sp.add_argument("--raw", action="store_true", help="10%% 구간으로 묶지 않고 100칸 원본(영상 길이를 알면 초 열 포함)")
    sp.add_argument("--audience", choices=sorted(AUDIENCE_FILTERS), default="organic",
                    help="시청 집단. organic(기본)은 자연 유입만(광고 시청 제외), all은 광고 시청 포함 전체")
    common(sub.add_parser("audience", help="연령·성별 시청자 비율"))
    common(sub.add_parser("geo", help="국가별 상위 10"))
    common(sub.add_parser("device", help="기기별, 재생 위치별 조회수"))
    sp = sub.add_parser("sources", help="유입 상세(검색어, 추천 영상 등, 조회수 상위 25개)")
    common(sp)
    sp.add_argument("--type", default="YT_SEARCH", help="유입 유형 (YT_SEARCH, RELATED_VIDEO, EXT_URL, YT_CHANNEL 등)")
    common(sub.add_parser("subs", help="구독자/비구독자별 조회·평균 시청시간"))
    common(sub.add_parser("top", help="조회수 상위 영상 15개"))

    args = p.parse_args()
    if hasattr(args, "end"):
        try:
            end = dt.date.fromisoformat(args.end or default_end())
            start = dt.date.fromisoformat(args.start) if args.start else end - dt.timedelta(days=27)
        except ValueError:
            die("날짜는 YYYY-MM-DD로 줘요")
        if start > end:
            die("시작일(%s)이 종료일(%s)보다 늦어요" % (start.isoformat(), end.isoformat()))
        args.start, args.end = start.isoformat(), end.isoformat()
    fn = {"videos": cmd_videos, "summary": cmd_summary, "traffic": cmd_traffic,
          "reach": cmd_reach, "daily": cmd_daily, "retention": cmd_retention,
          "audience": cmd_audience, "geo": cmd_geo, "device": cmd_device,
          "sources": cmd_sources, "subs": cmd_subs, "top": cmd_top}[args.cmd]
    # 주 요청의 API 오류는 safe()가 「오류 상태코드: 문구」 한 줄과 종료 1로 낸다(reach의 400은 cmd_reach가 안내를 붙여 낸다).
    # 보조 요청(top 제목, videos 다음 쪽과 다음 묶음, device 한쪽, retention --raw 길이)의 오류는 명령이 args.errors에 모으고,
    # 받은 것을 낸 뒤 여기 한 곳에서 오류 줄을 낸다(--json이면 JSON이 깨지지 않게 표준 오류로). 오류가 하나라도 있으면 종료 1.
    args.errors = []
    if not safe(lambda: fn(args)):
        sys.exit(1)
    for e in args.errors:
        print(e, file=sys.stderr if args.json else sys.stdout)
    if args.errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
