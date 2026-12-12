"""YouTube 채널 통계 도구 (Data API v3 + Analytics API). 읽기 전용 범위만 쓴다."""
import argparse
import contextlib
import datetime as dt
import json
import logging
import math
import os
import re
import sys
import tempfile
import unicodedata
import webbrowser

SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]
CONF_DIR = os.environ.get("YOUTUBE_STATS_CONFIG_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.config"), "youtube-stats"
)
SECRET_PATH = os.path.join(CONF_DIR, "client_secret.json")
TOKEN_PATH = os.path.join(CONF_DIR, "token.json")
LOGIN_CALLBACK_TIMEOUT = 180
LOGIN_EXCHANGE_TIMEOUT = 30
SECRET_MISSING_MSG = "설정 폴더에 client_secret.json이 없어요. README의 OAuth 준비 단계를 확인해요."


def die(msg, out=None):
    print(msg, file=out or sys.stderr)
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
    """API 요청 실패. 상태 코드와 판독한 403 사유를 요청 진단과 함께 전달한다."""

    def __init__(self, text, status=None, reason=None):
        super().__init__(text)
        self.status = status
        self.reason = reason


def status_of(e):
    """HttpError나 ApiError의 HTTP 상태코드, 없으면 None."""
    if isinstance(e, ApiError):
        return e.status
    return getattr(getattr(e, "resp", None), "status", None)


RATE_LIMIT_REASONS = ("rateLimitExceeded", "userRateLimitExceeded")


def should_stop_video_requests(error):
    return error.status == 429 or (error.status == 403 and error.reason in RATE_LIMIT_REASONS)


def api_failure(e):
    """외부 예외의 요청 주소나 본문을 복사하지 않고 실패 종류만 전달한다."""
    if isinstance(e, ApiError):
        return e
    status = status_of(e)
    if status == 429:
        return ApiError("오류 429: 요청 속도 한도에 도달했어요. 잠시 뒤 다시 실행해요.", status)
    if status == 403:
        try:
            body = json.loads(getattr(e, "content", b""))
        except (TypeError, ValueError):
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        entries = error.get("errors") if isinstance(error, dict) else None
        if isinstance(entries, list):
            reasons = [entry.get("reason") for entry in entries if isinstance(entry, dict)]
            messages = (
                (("insufficientPermissions",), "필요한 권한이 부족해요. " + SCOPE_RECOVERY),
                (("quotaExceeded", "dailyLimitExceeded"), "API 할당량을 초과했어요. 할당량이 다시 사용 가능해진 뒤 실행해요."),
                (RATE_LIMIT_REASONS, "요청 속도 한도를 초과했어요. 요청 간격을 늘려 다시 실행해요."),
            )
            for group, message in messages:
                for reason in group:
                    if reason in reasons:
                        return ApiError("오류 403: " + message, status, reason)
    if type(status) is int and 100 <= status <= 599:
        return ApiError("오류 %d: API 요청 실패" % status, status)
    if isinstance(e, TimeoutError):
        return ApiError("오류: API 요청 시간 초과", status)
    if isinstance(e, OSError):
        return ApiError("오류: 연결 또는 로컬 파일 처리 실패", status)
    return ApiError("오류: API 요청 또는 인증 처리 실패", status)


def error_text(e):
    return str(api_failure(e))


@contextlib.contextmanager
def quiet_request_logs():
    """SDK의 디버그 로그에는 인증 교환 본문이나 요청 URL이 들어갈 수 있다."""
    names = ("google_auth_oauthlib.flow", "requests_oauthlib.oauth2_session",
             "oauthlib.oauth2.rfc6749", "googleapiclient.http", "googleapiclient.discovery",
             "google.auth.transport.requests", "google.oauth2._client", "google.oauth2.credentials",
             "urllib3.connectionpool")
    loggers = [(logging.getLogger(name), logging.getLogger(name).disabled) for name in names]
    try:
        for logger, _ in loggers:
            logger.disabled = True
        yield
    finally:
        for logger, disabled in loggers:
            logger.disabled = disabled


def has_nonfinite(value):
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(map(has_nonfinite, value.values()))
    if isinstance(value, list):
        return any(map(has_nonfinite, value))
    return False


def execute(make):
    """요청 객체를 만들고 실행한 뒤 응답 본문을 확인한다. 각 단계의 실패는 ApiError로 전달한다."""
    try:
        with quiet_request_logs():
            body = make().execute()
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001  SDK 예외의 원본과 요청 내용은 남기지 않는다
        failure = api_failure(e)
    else:
        if not isinstance(body, dict):
            raise ApiError("오류 응답 꼴: 본문이 dict가 아님")
        if "error" in body:
            raise ApiError("오류 200: API 응답에 오류가 있음", 200)
        if has_nonfinite(body):
            raise ApiError("오류 응답 꼴: 유한하지 않은 수가 있음")
        return body
    raise failure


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
    갱신 오류는 원인에 따라 재로그인 또는 재시도를 안내한다."""
    try:
        with quiet_request_logs():
            return build_service(name, version)
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001
        failure = api_failure(e)
    raise failure


def parse_items(items, parse, what, errors):
    """응답 항목마다 parse(항목)을 guard 안에서 부른다. [(항목, parse 결과)]와 {항목 ID: 오류 문구}를 돌려준다.

    꼴이 어긋난 항목(필수 필드가 없거나 타입이 다름)만 「오류 응답 꼴: …」 실패로 errors에 남기고 나머지를 계속한다.
    API가 빼고 줄 수 있다고 알려진 선택 필드(길이, 조회수, 구독자 수, 설명)는 parse 안에서 None(모름)으로 읽는다.
    """
    good, bad = [], {}
    for i, item in enumerate(items or []):
        key = item.get("id") if isinstance(item, dict) else None
        try:
            good.append((item, parse(item)))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            ordinal = "#%d" % (i + 1)
            msg = "오류 응답 꼴: 항목을 읽지 못함 (%s %s)" % (what, ordinal)
            bad[key if isinstance(key, str) and key else ordinal] = msg
            errors.append(msg)
    return good, bad


def table(body):
    """Analytics 응답을 (머리 이름 목록, 행 목록)으로 읽는다. 열은 필수이고 rows 생략은 빈 결과다."""
    columns = body.get("columnHeaders")
    rows = body.get("rows", [])
    if not isinstance(columns, list) or not columns:
        raise ApiError("오류 응답 꼴: columnHeaders에 열 목록이 없음")
    heads = [h.get("name") if isinstance(h, dict) else None for h in columns]
    if any(not isinstance(h, str) or not h for h in heads) or len(set(heads)) != len(heads):
        raise ApiError("오류 응답 꼴: 열 이름이 없거나 중복됨")
    if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
        raise ApiError("오류 응답 꼴: rows가 행 목록이 아님")
    return heads, rows


def windows_token_fd(path, flags):
    """Windows에서 파일을 열기 전부터 상속을 끊고 파일 소유자만 허용한다."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p),
                    ("inheritable", wintypes.BOOL)]

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    parse = security.ConvertStringSecurityDescriptorToSecurityDescriptorW
    parse.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                      ctypes.POINTER(wintypes.DWORD))
    parse.restype = wintypes.BOOL
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.POINTER(SecurityAttributes), wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    local_free = kernel.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    # OW is OWNER RIGHTS. D:P protects the DACL from parent inheritance.
    if not parse("D:P(A;;FA;;;OW)", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        generic_write, create_new, normal_file = 0x40000000, 1, 0x80
        handle = create(path, generic_write, 0, ctypes.byref(attrs), create_new, normal_file, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        local_free(descriptor)
    try:
        return msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
    except OSError:
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        close(handle)
        os.unlink(path)
        raise


def private_token_file():
    if os.name == "nt":
        import uuid

        path = os.path.join(CONF_DIR, ".token-" + uuid.uuid4().hex)
        return open(path, "x", encoding="utf-8", opener=windows_token_fd)
    # NamedTemporaryFile creates a new file with mode 0600 on POSIX.
    return tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONF_DIR,
                                       prefix=".token-", delete=False)


def save_token(payload):
    os.makedirs(CONF_DIR, mode=0o700, exist_ok=True)
    staged = None
    try:
        with private_token_file() as f:
            staged = f.name
            if os.name == "posix":
                os.fchmod(f.fileno(), 0o600)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(staged, TOKEN_PATH)
        staged = None
    finally:
        if staged is not None:
            os.unlink(staged)


SCOPE_RECOVERY = ("설정 폴더에 token.json이 있으면 이름을 바꿔 보관해요. "
                  "Google 계정의 앱 연결을 해제한 뒤 다시 실행하고 YouTube 및 Analytics 읽기 권한에 모두 동의해요.")


def check_scopes(granted):
    if granted is None:
        raise ApiError("오류 인증: 승인 범위를 확인할 수 없어요. " + SCOPE_RECOVERY)
    if not set(SCOPES).issubset(granted):
        raise ApiError("오류 인증: 필요한 권한이 부족해요. " + SCOPE_RECOVERY)


def credential_scopes(creds):
    return creds.granted_scopes if creds.granted_scopes is not None else creds.scopes


def refresh_revoked(exc):
    from google.auth.exceptions import RefreshError

    return isinstance(exc, RefreshError) and any(
        (isinstance(arg, dict) and arg.get("error") == "invalid_grant")
        or (isinstance(arg, str) and (arg == "invalid_grant" or arg.startswith("invalid_grant:")))
        for arg in exc.args
    )


def refresh_failure(exc):
    if refresh_revoked(exc):
        return ApiError("오류 인증: 승인이 폐기되었어요. 설정 폴더의 token.json 이름을 바꿔 보관하고 명령을 다시 실행해 로그인해요.")
    return ApiError("오류 인증: 토큰 갱신 실패. 연결을 확인한 뒤 다시 실행해요.")


def get_credentials():
    if not os.path.exists(SECRET_PATH):
        raise ApiError(SECRET_MISSING_MSG)
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib import flow as oauth_flow
    from requests.exceptions import Timeout as RequestsTimeout

    creds = None
    if os.path.exists(TOKEN_PATH):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_PATH)
        except Exception:
            creds = None
    if creds:
        check_scopes(credential_scopes(creds))
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            with quiet_request_logs():
                creds.refresh(Request())
        except Exception as exc:
            failure = refresh_failure(exc)
            if not refresh_revoked(exc):
                raise failure
            creds = None
    if not creds or not creds.valid:
        class TimedInstalledAppFlow(oauth_flow.InstalledAppFlow):
            def fetch_token(self, **kwargs):
                # run_local_server's timeout only applies to the local callback.
                kwargs.setdefault("timeout", LOGIN_EXCHANGE_TIMEOUT)
                try:
                    return super().fetch_token(**kwargs)
                except Warning as warning:
                    token = getattr(warning, "token", None)
                    granted = getattr(warning, "new_scope", None)
                    if not isinstance(token, dict) or granted is None:
                        raise
                check_scopes(granted)
                # OAuthlib rejects extra scopes before the session can keep the parsed token.
                self.oauth2session.token = token
                return token

        print("브라우저에서 Google 로그인을 완료해요.", file=sys.stderr)
        failure = None
        with quiet_request_logs():
            flow = TimedInstalledAppFlow.from_client_secrets_file(SECRET_PATH, SCOPES)
            try:
                creds = flow.run_local_server(port=0, authorization_prompt_message=None,
                                              timeout_seconds=LOGIN_CALLBACK_TIMEOUT, prompt="consent")
            except RequestsTimeout:
                failure = "오류 인증: 토큰 교환 시간 초과. 연결을 확인한 뒤 명령을 다시 실행해요."
            except (oauth_flow.WSGITimeoutError, TimeoutError, webbrowser.Error):
                failure = "오류 인증: 로그인이 완료되지 않았어요. 기본 브라우저를 확인한 뒤 명령을 다시 실행해요."
        if failure:
            raise ApiError(failure)
    granted = credential_scopes(creds)
    check_scopes(granted)
    # The SDK cannot reload an authorized-user file without a refresh token.
    if not isinstance(creds.refresh_token, str) or not creds.refresh_token.strip():
        raise ApiError("오류 인증: 갱신 토큰을 받지 못했어요. Google 계정의 앱 연결을 확인하고 다시 로그인해요.")
    token_data = json.loads(creds.to_json())
    token_data["scopes"] = list(granted)
    payload = json.dumps(token_data)
    unreadable = False
    try:
        Credentials.from_authorized_user_info(json.loads(payload))
    except (AttributeError, TypeError, ValueError):
        unreadable = True
    if unreadable:
        raise ApiError("오류 인증: 다시 읽을 수 없는 자격 증명이라 저장하지 않았어요.")
    save_token(payload)
    return creds


def build_service(name, version):
    from googleapiclient.discovery import build

    creds = get_credentials()
    refresh = creds.refresh

    def checked_refresh(request):
        check_scopes(credential_scopes(creds))
        try:
            refresh(request)
        except Exception as exc:
            raise refresh_failure(exc) from None
        try:
            check_scopes(credential_scopes(creds))
        except ApiError:
            # The SDK has already set the new token. Clear it before this service can reuse it.
            creds.token = None
            raise

    creds.refresh = checked_refresh
    return build(name, version, credentials=creds, cache_discovery=False)


# Estimate two cells for emoji-style symbols and common emoji joined with U+200D.
_EMOJI_SYMBOL = r"[\u2194-\u21ff\u2300-\u23ff\u25aa-\u27bf\u2934-\u2935\u2b00-\u2bff]"
_EMOJI_COMPONENT = rf"(?:[\U0001f300-\U0001faff]\ufe0f?|{_EMOJI_SYMBOL}\ufe0f)[\U0001f3fb-\U0001f3ff]?"
_TABLE_EMOJI = re.compile(rf"{_EMOJI_COMPONENT}(?:\u200d{_EMOJI_COMPONENT})+|{_EMOJI_SYMBOL}\ufe0f")


def display_width(text):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in _TABLE_EMOJI.sub("  ", text)
               if unicodedata.category(ch) not in ("Mn", "Me", "Cf") and not "\U0001f3fb" <= ch <= "\U0001f3ff")


def print_table(headers, rows):
    cells = [[("" if c is None else " ".join(str(c).replace("\t", " ").splitlines())) for c in r] for r in rows]
    widths = [display_width(h) for h in headers]
    for r in cells:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], display_width(c))

    def line(row):
        return "  ".join(c + " " * (widths[i] - display_width(c)) for i, c in enumerate(row)).rstrip()

    print(line(headers))
    print(line(["-" * w for w in widths]))
    for r in cells:
        print(line(r))


def emit(headers, rows, as_json):
    if as_json:
        print(json.dumps([dict(zip(headers, r)) for r in rows], ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print_table(headers, rows)


def response_items(body):
    items = body.get("items")
    if not isinstance(items, list):
        raise ApiError("오류 응답 꼴: items가 목록이 아님")
    return items


def is_video_id(value):
    return isinstance(value, str) and bool(value) and all(c.isascii() and (c.isalnum() or c in "-_") for c in value)


def upload_id(item):
    vid = item["contentDetails"]["videoId"]
    if not is_video_id(vid):
        raise ValueError("videoId")
    return vid


def video_count(value):
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:  # Python limits decimal strings with too many digits
            pass
    return None


def video_title(item):
    vid, title = item["id"], item["snippet"]["title"]
    if not isinstance(vid, str) or not vid or not isinstance(title, str):
        raise ValueError("id or title")
    return vid, title


def cmd_videos(args):
    yt = service("youtube", "v3")
    ch = execute(lambda: yt.channels().list(part="contentDetails", mine=True))  # 주 요청: 실패하면 safe()가 한 줄
    items = response_items(ch)
    if not items:
        die("내 채널을 찾지 못했어요", sys.stderr if args.json else sys.stdout)
    try:
        uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    except (KeyError, TypeError):
        uploads = None
    if not isinstance(uploads, str) or not uploads.strip():
        raise ApiError("오류 응답 꼴: 채널의 업로드 재생목록 ID가 없음")
    # 보조 요청이 실패하면 받은 상세 행을 출력하고, 오류는 main()이 끝에 낸다(종료 1).
    headers = ["id", "제목", "공개일", "조회수", "좋아요", "댓글"]
    ids, token = {}, None
    seen_tokens = set()
    while True:
        try:
            r = execute(lambda: yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                                        pageToken=token))
        except ApiError as e:
            what = "업로드 목록 다음 쪽, 그 뒤 영상 빠짐" if token else "업로드 목록을 받지 못함"
            stop_requests = should_stop_video_requests(e)
            if stop_requests and ids:
                what += ", 확보한 ID의 상세 조회 생략"
            args.errors.append("%s (%s)" % (e, what))
            if stop_requests:
                emit(headers, [], args.json)
                return
            break
        try:
            items = response_items(r)
        except ApiError as e:
            args.errors.append("%s (업로드 목록, 그 뒤 영상 빠짐)" % e)
            break
        ids.update((vid, None) for _, vid in parse_items(items, upload_id, "업로드 목록 항목", args.errors)[0])
        if "nextPageToken" not in r:
            break
        token = r["nextPageToken"]
        if not isinstance(token, str) or not token.strip():
            args.errors.append("오류 응답 꼴: 잘못된 다음 쪽 토큰 (업로드 목록, 그 뒤 영상 빠짐)")
            break
        if token in seen_tokens:
            args.errors.append("오류 응답 꼴: 같은 다음 쪽 토큰이 되풀이됨 (업로드 목록, 그 뒤 영상 빠짐)")
            break
        seen_tokens.add(token)

    def row(v):
        vid, title = video_title(v)
        published_at = v["snippet"]["publishedAt"]
        if not isinstance(published_at, str):
            raise ValueError("publishedAt")
        published = dt.datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if published.tzinfo is None:
            raise ValueError("publishedAt")
        try:
            date = published.astimezone(dt.timezone.utc).date().isoformat()
        except OverflowError as e:
            raise ValueError("publishedAt") from e
        st = v.get("statistics")
        # Data API는 수치를 문자열로 준다. 읽을 수 없는 값만 빈칸으로 남긴다.
        counts = [video_count(st.get(k)) if isinstance(st, dict) else None
                  for k in ("viewCount", "likeCount", "commentCount")]
        return [vid, title, date, *counts]

    ids = list(ids)
    rows = []
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        try:
            r = execute(lambda: yt.videos().list(part="snippet,statistics", id=",".join(batch)))
        except ApiError as e:
            args.errors.append("%s (영상 %d~%d번 통계, 그 영상들 빠짐)" % (e, i + 1, min(i + 50, len(ids))))
            if should_stop_video_requests(e):
                if i + len(batch) < len(ids):
                    args.errors[-1] += ", 그 뒤 영상도 빠짐"
                break
            continue
        try:
            items = response_items(r)
        except ApiError as e:
            args.errors.append("%s (영상 %d~%d번 통계, 그 영상들 빠짐)" % (e, i + 1, min(i + 50, len(ids))))
            continue
        requested = set(batch)
        returned = set()
        for _, details in parse_items(items, row, "영상 통계", args.errors)[0]:
            vid = details[0]
            if vid not in requested:
                args.errors.append("오류 응답 꼴: 요청하지 않은 영상 통계가 있음")
            elif vid in returned:
                args.errors.append("오류 응답 꼴: 중복 영상 통계가 있음")
            else:
                rows.append(details)
                returned.add(vid)
        missing = [vid for vid in batch if vid not in returned]
        if missing:
            args.errors.append("오류 응답 꼴: 영상 통계 일부 빠짐 (%s)" % ", ".join(missing))
    emit(headers, rows, args.json)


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
    make_service = getattr(args, "_analytics_service", lambda: build_service("youtubeAnalytics", "v2"))
    headers, rows = table(execute(lambda: make_service().reports().query(**kw)))
    required = dimensions.split(",") if dimensions else []
    if dimensions != "elapsedVideoTimeRatio":
        required += metrics.split(",")
    if not set(required).issubset(headers):
        raise ApiError("오류 응답 꼴: columnHeaders에 요청한 차원 또는 필수 지표가 없음")
    if any(len(row) > len(headers) or (len(row) != len(headers) and dimensions != "elapsedVideoTimeRatio")
           for row in rows):
        raise ApiError("오류 응답 꼴: 열과 행의 길이가 맞지 않음")
    return headers, rows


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
    try:
        from googleapiclient.errors import HttpError
    except ImportError:  # 라이브러리가 없으면 HttpError가 올라올 일도 없다. except 절을 평가하다 traceback이 나지 않게 한다.
        return (ApiError,)

    return (ApiError, HttpError)


def cmd_reach(args):
    try:
        headers, rows = query(args, "videoThumbnailImpressions,videoThumbnailImpressionsClickRate")
    except api_errors() as e:
        if status_of(e) == 400:
            die("%s (API에서 노출 지표를 못 받음)" % error_text(e), sys.stderr if args.json else sys.stdout)
        raise  # 그 밖의 오류는 main의 safe()가 한 줄로 낸다
    emit(headers, rows, args.json)


def safe(fn, out=None):
    """주 요청의 API 오류는 「오류 상태코드: 문구」 한 줄만 보여 주고 False를 돌려준다(main이 종료 코드 1로 끝낸다).
    API 오류가 아닌 예외(프로그램 결함)는 잡지 않는다."""
    try:
        fn()
    except api_errors() as e:
        print(error_text(e), file=out or sys.stderr)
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
        die("--video가 필요해요", sys.stderr if args.json else sys.stdout)
    audience = getattr(args, "audience", "organic")
    headers, rows = query(args, "audienceWatchRatio,relativeRetentionPerformance",
                          "elapsedVideoTimeRatio", "elapsedVideoTimeRatio",
                          filters=AUDIENCE_FILTERS[audience])
    columns = ["elapsedVideoTimeRatio", "audienceWatchRatio", "relativeRetentionPerformance"]
    positions = [headers.index(name) if name in headers else None for name in columns]
    points = []
    for row in rows:
        point = [row[i] if i is not None and i < len(row) else None for i in positions]
        ratio = point[0]
        if type(ratio) not in (int, float) or not 0 < ratio <= 1:
            raise ApiError("오류 응답 꼴: 유지율 지점의 위치를 읽을 수 없음")
        if any(v is not None and (type(v) not in (int, float) or not abs(v) <= sys.float_info.max) for v in point[1:]):
            raise ApiError("오류 응답 꼴: 유지율 값이 유한한 수가 아님")
        points.append(point)

    def show(h, r):  # 시청 집단을 출력에 붙인다(JSON은 행마다 audience 키, 표는 머리 한 줄)
        if args.json:
            emit(h + ["audience"], [list(x) + [audience] for x in r], True)
        else:
            print("시청 집단: %s" % AUDIENCE_LABELS[audience])
            emit(h, r, False)

    if getattr(args, "raw", False):
        # 영상 길이는 초 열을 붙이는 보조 조회다. 실패해도 받은 곡선은 내고, 오류는 main()이 끝에 낸다(종료 1).
        # 영상을 못 찾거나 길이 필드가 없거나 0(P0D)이면 모름이라 초 열 없이 낸다(오류 아님).
        r, err = call(lambda: build_service("youtube", "v3").videos().list(part="contentDetails", id=args.video),
                      "영상 길이 조회 실패, 초 열 없음", args.errors)
        dur = None
        if not err:
            try:
                items = response_items(r)
                if items:
                    if len(items) != 1 or not isinstance(items[0], dict) or items[0].get("id") != args.video:
                        raise ApiError("오류 응답 꼴: 요청한 영상의 길이 응답과 일치하지 않음")
                    dur = duration_of(items[0])
            except ApiError as e:
                args.errors.append("%s (영상 길이, 초 열 없음)" % e)
            except (KeyError, TypeError, ValueError, AttributeError):
                args.errors.append("오류 응답 꼴: 영상 길이를 읽지 못함 (초 열 없음)")
        if dur:
            out = [[r[0], round(r[0] * dur, 2), r[1], r[2]] for r in points]
            show(["elapsedVideoTimeRatio", "초", "audienceWatchRatio", "relativeRetentionPerformance"], out)
        else:
            show(columns, points)
        return
    buckets = {}
    for r in points:
        buckets.setdefault(bucket_index(r[0]), []).append(r)

    def average(values):
        valid = [v for v in values if v is not None]
        return round(sum(v / len(valid) for v in valid), 4) if valid else None

    out = []
    for b, g in sorted(buckets.items()):
        out.append(["%d~%d%%" % (b * 10, b * 10 + 10),
                    average(x[1] for x in g), average(x[2] for x in g)])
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
    cached = []

    def analytics_service():
        if not cached:
            try:
                cached.append((build_service("youtubeAnalytics", "v2"), None))
            except Exception as exc:
                cached.append((None, exc))
        instance, error = cached[0]
        if error is not None:
            raise error
        return instance

    args._analytics_service = analytics_service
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
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))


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
    metrics = "views,estimatedMinutesWatched,averageViewPercentage,subscribersGained"
    if args.video is None:
        headers, rows = query(args, metrics, "video", "-views", max_results=15)
    else:
        # The ranked report supports geographic filters. The basic report supports a single video.
        headers, rows = query(args, metrics)
        headers = ["video", *headers]
        rows = [[args.video, *row] for row in rows]
    titles = {}
    video_column = headers.index("video")
    ranked = []
    for row in rows:
        if is_video_id(row[video_column]):
            ranked.append(row)
        else:
            args.errors.append("오류 응답 꼴: 순위의 영상 ID가 잘못됨")
    ids = list(dict.fromkeys(row[video_column] for row in ranked))
    if ids:
        # 제목은 보조 조회다. 실패해도 받은 통계 행은 제목 빈칸으로 내고, 오류는 main()이 끝에 낸다(종료 1)
        r, err = call(lambda: build_service("youtube", "v3").videos().list(part="snippet", id=",".join(ids)),
                      "제목 조회 실패, 제목 빈칸", args.errors)
        if not err:
            try:
                items = response_items(r)
            except ApiError as e:
                args.errors.append("%s (제목 조회, 제목 빈칸)" % e)
            else:
                titles = dict(title for _, title in parse_items(items, video_title, "제목", args.errors)[0])
                missing = [vid for vid in ids if vid not in titles]
                if missing:
                    args.errors.append("오류 응답 꼴: 일부 영상 제목이 빠져 빈칸으로 둬요 (%s)" % ", ".join(missing))
    insert_at = video_column + 1
    rows = [row[:insert_at] + [titles.get(row[video_column], "")] + row[insert_at:] for row in ranked]
    emit(headers[:insert_at] + ["제목"] + headers[insert_at:], rows, args.json)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "오류: 인자를 확인해요. 옵션은 --help로 볼 수 있어요.\n")


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = _Parser(description="YouTube 채널 통계 (읽기 전용 / read-only)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, ranged=True):
        sp.add_argument("--json", action="store_true", help="결과는 JSON으로, 진단은 표준 오류로 출력")
        if ranged:
            # 기본값은 인자를 읽은 뒤 정한다. 시작일이 지정한 --end를 따라가야 해서다.
            sp.add_argument("--start", help="시작일 YYYY-MM-DD (기본 end-27일, 28일 기간)")
            sp.add_argument("--end", help="종료일 YYYY-MM-DD (기본 태평양 기준 어제, Analytics 날짜와 같은 기준)")
            sp.add_argument("--video", metavar="ID",
                            help="11자 영상 ID로 좁히기. 하이픈으로 시작하면 --video=-ID 형식으로 입력")

    common(sub.add_parser("videos", help="업로드 영상 목록(공개일은 UTC)",
                          description="공개일 열은 UTC 날짜예요. Analytics 기간은 태평양 시간 기준이에요."),
           ranged=False)
    sp = sub.add_parser("summary", help="기간 요약")
    common(sp)
    sp.add_argument("--by", choices=["day"], help="day면 날짜별")
    common(sub.add_parser("traffic", help="유입 경로"))
    common(sub.add_parser("reach", help="노출수와 노출 클릭률"))

    common(sub.add_parser("daily", help="날짜별 조회·시청시간·구독"))
    sp = sub.add_parser("retention", help="시청 유지율(10%% 구간, --video 필수, 기본은 자연 유입만)")
    common(sp)
    sp.add_argument("--raw", action="store_true", help="10%% 구간으로 묶지 않고 100칸 원본(요청한 영상의 길이를 알면 초 열 포함)")
    sp.add_argument("--audience", choices=sorted(AUDIENCE_FILTERS), default="organic",
                    help="시청 집단. organic(기본)은 자연 유입만(광고 시청 제외), all은 광고 시청 포함 전체")
    common(sub.add_parser("audience", help="연령·성별 시청자 비율"))
    common(sub.add_parser("geo", help="국가별 상위 10"))
    common(sub.add_parser("device", help="기기별, 재생 위치별 조회수",
                          description='--json에서 보고서가 실패하면 해당 키의 값은 {"오류": "문구"}이고, '
                                      "성공한 값은 배열이에요. 오류는 표준 오류에도 나오고 종료 코드는 1이에요."))
    sp = sub.add_parser("sources", help="유입 상세(검색어, 추천 영상 등, 조회수 상위 25개)")
    common(sp)
    sp.add_argument("--type", default="YT_SEARCH", help="유입 유형 (YT_SEARCH, RELATED_VIDEO, EXT_URL, YT_CHANNEL 등)")
    common(sub.add_parser("subs", help="구독자/비구독자별 조회·평균 시청시간"))
    common(sub.add_parser("top", help="조회수 상위 영상 15개",
                          description="조회수 상위 영상 15개를 봐요. --video를 주면 해당 영상의 기간 통계를 봐요."))

    args = p.parse_args()
    video = getattr(args, "video", None)
    if video is not None and (len(video) != 11 or not is_video_id(video)):
        p.exit(2, "오류: --video에 영문자, 숫자, 하이픈 또는 밑줄로 된 11자 영상 ID 하나를 입력해요.\n")
    out = sys.stderr if args.json else sys.stdout
    if hasattr(args, "end"):
        try:
            end = dt.date.fromisoformat(args.end if args.end is not None else default_end())
            start = dt.date.fromisoformat(args.start) if args.start is not None else end - dt.timedelta(days=27)
            if args.start not in (None, start.isoformat()) or args.end not in (None, end.isoformat()):
                raise ValueError("YYYY-MM-DD")
        except (ValueError, OverflowError):
            die("날짜는 YYYY-MM-DD로, 시작일과 종료일은 0001~9999년 안에서 줘요.", out)
        if start > end:
            die("시작일(%s)이 종료일(%s)보다 늦어요" % (start.isoformat(), end.isoformat()), out)
        args.start, args.end = start.isoformat(), end.isoformat()
    fn = {"videos": cmd_videos, "summary": cmd_summary, "traffic": cmd_traffic,
          "reach": cmd_reach, "daily": cmd_daily, "retention": cmd_retention,
          "audience": cmd_audience, "geo": cmd_geo, "device": cmd_device,
          "sources": cmd_sources, "subs": cmd_subs, "top": cmd_top}[args.cmd]
    # 주 요청의 API 오류는 safe()가 「오류 상태코드: 문구」 한 줄과 종료 1로 낸다(reach의 400은 cmd_reach가 안내를 붙여 낸다).
    # 보조 요청(top 제목, videos 다음 쪽과 다음 묶음, device 한쪽, retention --raw 길이)의 오류는 명령이 args.errors에 모으고,
    # 받은 것을 낸 뒤 여기 한 곳에서 오류 줄을 낸다(--json이면 JSON이 깨지지 않게 표준 오류로). 오류가 하나라도 있으면 종료 1.
    args.errors = []
    if not safe(lambda: fn(args), out):
        sys.exit(1)
    for e in args.errors:
        print(e, file=out)
    if args.errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
