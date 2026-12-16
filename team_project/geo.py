"""位置（緯度・経度）と距離のしくみ

- town_only(address): 住所から番地・建物名を外し、町名までにする（外部に送るのはここまで）
- geocode(text): 地名から緯度・経度を求める（国土地理院の住所検索。無料・キー不要）
- distance_km(...): 2点のあいだの距離（km）
- filter_requests(...): 学生の「基準の場所からの距離」と「空き時間」で依頼を絞り込む

国土地理院の住所検索を使うときの決まり（地理院地図の利用規約に沿って使う）:
- サーバーに負荷をかけない: 通信するのは「依頼を保存するとき」と「学生が場所を入れて探すとき」の
  1回ずつだけ。同じ地名は覚えておいて使い回す。まとめて大量に送る処理は作らない。
- 個人情報を送らない: 番地・建物名は外し、町名まで（例: 東京都北区赤羽台一丁目）だけを送る。
- 出典を書く: 距離を表示する画面に「出典：国土地理院」を表示する。
- 予告なく止まる前提で使う: 失敗しても依頼の保存や一覧は止めない（位置が空になるだけ）。

テスト中（settings.TESTING）や GEOCODING_ENABLED=False のときは通信せず None を返す。
"""
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, time
from functools import lru_cache

from django.conf import settings
from django.utils import timezone

GSI_SEARCH_URL = "https://msearch.gsi.go.jp/address-search/AddressSearch?q="

# 学生が選べる距離（km）
DISTANCE_CHOICES = [1, 3, 5]

# 町名までしか分からないので、画面には 0.5km 単位の目安で見せる
DISTANCE_STEP_KM = 0.5

ATTRIBUTION = "出典：国土地理院"

_ZEN_TO_HAN = str.maketrans("０１２３４５６７８９－ー―‐", "0123456789----")
# 「一丁目」「２丁目」まで（丁目は町名の一部として残す）
_CHOME_RE = re.compile(r"^(.*?[0-9一二三四五六七八九十〇]+丁目)")
# 番地が始まるところ（数字、または「番地」「番」「号」）
_BANCHI_RE = re.compile(r"[0-9]|[一二三四五六七八九十〇]+(番地?|号)")


def town_only(address):
    """住所から番地・建物名を外して、町名までにする（例: 赤羽台1-2-3 ひまわり荘 → 赤羽台）

    外部（国土地理院）に送るのは、この結果だけ。
    """
    text = (address or "").strip().translate(_ZEN_TO_HAN)
    text = re.split(r"[\s　]", text, maxsplit=1)[0]          # 空白のあとは建物名など
    m = _CHOME_RE.match(text)
    if m:
        return m.group(1)
    m = _BANCHI_RE.search(text)
    if m:
        text = text[:m.start()]
    return text.rstrip("-の")


def _enabled():
    return getattr(settings, "GEOCODING_ENABLED", True) and not getattr(settings, "TESTING", False)


@lru_cache(maxsize=256)
def _geocode_cached(text):
    url = GSI_SEARCH_URL + urllib.parse.quote(text)
    req = urllib.request.Request(url, headers={"User-Agent": "kokoniiruyo-app"})
    try:
        # 待ちすぎない（止まっていても画面がすぐ返るように）
        with urllib.request.urlopen(req, timeout=3) as res:
            data = json.load(res)
        lng, lat = data[0]["geometry"]["coordinates"]
        return float(lat), float(lng)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError,
            KeyError, IndexError, TypeError):
        return None


def geocode(text):
    """地名 → (緯度, 経度)。見つからない・通信できないときは None

    番地・建物名は外して、町名までにしてから送る（個人情報を送らないため）。
    """
    text = town_only(text)
    if not text or not _enabled():
        return None
    return _geocode_cached(text)


def rounded_km(km):
    """距離を 0.5km 単位の目安にする（0km にはせず、最低 0.5km と見せる）"""
    return max(DISTANCE_STEP_KM, math.ceil(km / DISTANCE_STEP_KM) * DISTANCE_STEP_KM)


def distance_km(lat1, lng1, lat2, lng2):
    """2点のあいだの距離（km）。地球を球として計算する（数km程度なら十分な精度）"""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_time(value):
    try:
        # 画面の時間の欄からは "10:00" の形で届く。時差つきの値などは使わない
        return time.fromisoformat(value).replace(tzinfo=None) if value else None
    except ValueError:
        return None


def search_params(get):
    """学生の絞り込み条件を、画面の GET パラメータから読み取る（おかしな値は無視する）

    返す dict:
        lat, lng   … 基準の場所（「現在地を使う」で入る。または near を住所検索した結果）
        near       … 入力された基準の場所（大学・駅・住所など）
        near_error … near を住所検索できなかったとき True
        km         … 距離の上限（DISTANCE_CHOICES のどれか。なければ None）
        date, free_from, free_to … 空き時間
    """
    params = {
        "lat": _float(get.get("lat")),
        "lng": _float(get.get("lng")),
        "near": (get.get("near") or "").strip()[:100],
        "near_error": False,
        "km": None,
        "date": None,
        "free_from": _parse_time(get.get("free_from")),
        "free_to": _parse_time(get.get("free_to")),
    }
    km = _float(get.get("km"))
    if km in DISTANCE_CHOICES:
        params["km"] = int(km)
    try:
        params["date"] = datetime.strptime(get.get("date", ""), "%Y-%m-%d").date()
    except ValueError:
        pass
    # 緯度・経度が範囲外なら使わない
    if not (params["lat"] is not None and params["lng"] is not None
            and -90 <= params["lat"] <= 90 and -180 <= params["lng"] <= 180):
        params["lat"] = params["lng"] = None
    # 現在地がなく、場所が入力されていれば住所検索する
    if params["lat"] is None and params["near"]:
        point = geocode(params["near"])
        if point:
            params["lat"], params["lng"] = point
        else:
            params["near_error"] = True
    return params


def filter_requests(help_requests, params):
    """依頼のリストを、距離と空き時間で絞り込む。

    - 基準の場所があれば、各依頼に distance_km（0.5km 単位の目安）を付ける。
      距離の上限（km）が選ばれていれば、それより遠い依頼と、位置が分からない依頼は外す。
      （絞り込みは丸める前の距離で行う）
    - 空き時間（日にち＋何時から〜何時まで）が選ばれていれば、
      その時間の中に収まる依頼だけを残す。日にちがなければ、どの日でも時間帯だけで比べる。
    """
    origin = (params["lat"], params["lng"]) if params["lat"] is not None else None
    tz = timezone.get_current_timezone()
    free_start = free_end = None
    if params["date"]:
        free_start = timezone.make_aware(
            datetime.combine(params["date"], params["free_from"] or time(0, 0)), tz)
        free_end = timezone.make_aware(
            datetime.combine(params["date"], params["free_to"] or time(23, 59, 59)), tz)

    result = []
    for r in help_requests:
        r.distance_km = None
        exact = None
        if origin and r.latitude is not None and r.longitude is not None:
            exact = distance_km(origin[0], origin[1], r.latitude, r.longitude)
            r.distance_km = rounded_km(exact)
        if params["km"] and origin:
            if exact is None or exact > params["km"]:
                continue
        if free_start and not (free_start <= r.start_at and r.end_at <= free_end):
            continue
        if not params["date"]:
            start, end = timezone.localtime(r.start_at, tz), timezone.localtime(r.end_at, tz)
            if params["free_from"] and start.time() < params["free_from"]:
                continue
            if params["free_to"] and (end.date() > start.date() or end.time() > params["free_to"]):
                continue
        r.sort_key = (exact is None, exact or 0, r.start_at)
        result.append(r)
    if origin:
        # 近い順（位置が分からない依頼は最後）
        result.sort(key=lambda r: r.sort_key)
    return result
