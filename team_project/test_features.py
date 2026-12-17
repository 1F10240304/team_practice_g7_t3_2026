"""トークテーマのAI生成・距離と空き時間での絞り込み・活動証明書・本番設定のテスト"""
import io
import json
from datetime import datetime, time, timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import ai, geo
from .models import HelpRequest, Review, SeniorProfile, StudentProfile, TalkTheme

User = get_user_model()

# 東京駅・新宿駅・赤羽駅（距離のテスト用）
TOKYO = (35.681236, 139.767125)
SHINJUKU = (35.690921, 139.700258)
AKABANE = (35.777570, 139.720910)


def _make_users():
    senior = User.objects.create_user(username="senior", password="pass")
    SeniorProfile.objects.create(user=senior, name="佐藤一郎", area="東京都北区")
    student = User.objects.create_user(username="student", password="pass")
    StudentProfile.objects.create(user=student, name="山田太郎", university="東洋大学 3年",
                                  training_completed_at=timezone.now(), id_verified=True)
    return senior, student


def _create(requester, title="電球の交換をお願いしたいです", days=3, hour=10, hours=2,
            point=None, **kwargs):
    day = timezone.localdate() + timedelta(days=days)
    start = timezone.make_aware(datetime.combine(day, time(hour, 0)))
    if point:
        kwargs["latitude"], kwargs["longitude"] = point
    return HelpRequest.objects.create(
        title=title, area="東京都北区", requester=requester,
        start_at=start, end_at=start + timedelta(hours=hours),
        location_type=HelpRequest.LocationType.ENTRANCE, **kwargs)


# =====================================================================
# 1. トークテーマのAI生成
# =====================================================================
class GenerateTalkThemeTests(TestCase):
    def test_テスト中はAIに通信しない(self):
        self.assertTrue(settings.TESTING)
        with mock.patch("urllib.request.urlopen") as urlopen:
            self.assertIsNone(ai._chat_json("system", "user"))
            self.assertEqual(ai.generate_talk_theme("電球の交換"), "")
        urlopen.assert_not_called()

    def test_AIの答えからテーマを取り出す(self):
        with mock.patch.object(ai, "_chat_json", return_value={"theme": "  昔の家の明かりの話を聞かせてください "}) as chat:
            self.assertEqual(ai.generate_talk_theme("電球の交換"), "昔の家の明かりの話を聞かせてください")
        # 依頼の内容をAIに渡している
        self.assertIn("電球の交換", chat.call_args.args[1])

    def test_長すぎる答えは切る(self):
        with mock.patch.object(ai, "_chat_json", return_value={"theme": "あ" * 300}):
            self.assertEqual(len(ai.generate_talk_theme("買い物")), 80)

    def test_使えないときは空文字(self):
        for answer in [None, {}, {"theme": 123}, {"theme": ""}]:
            with self.subTest(answer=answer), mock.patch.object(ai, "_chat_json", return_value=answer):
                self.assertEqual(ai.generate_talk_theme("買い物"), "")
        self.assertEqual(ai.generate_talk_theme("  "), "")

    def test_AIの通信はOpenAI互換の形で送る(self):
        body = json.dumps({"choices": [{"message": {"content": json.dumps({"theme": "好きな花の話"})}}]})
        response = mock.MagicMock()
        response.__enter__.return_value = io.BytesIO(body.encode())
        env = {"AI_MOP_BASE_URL": "https://ai.example/v1", "AI_MOP_API_KEY": "key"}
        with override_settings(TESTING=False), mock.patch.dict("os.environ", env), \
                mock.patch("urllib.request.urlopen", return_value=response) as urlopen:
            self.assertEqual(ai.generate_talk_theme("庭の草むしり"), "好きな花の話")
        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url, "https://ai.example/v1/chat/completions")
        self.assertEqual(req.headers["Authorization"], "Bearer key")


class TalkThemeSavedOnceTests(TestCase):
    def setUp(self):
        self.senior, self.student = _make_users()
        self.help_request = _create(self.senior, status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.client.force_login(self.student)

    def test_活動中の画面を初めて開いたときにAIで作って保存する(self):
        url = reverse("student_session_active", args=[self.help_request.pk])
        with mock.patch.object(ai, "generate_talk_theme", return_value="昔の家の明かりの話") as gen:
            self.assertContains(self.client.get(url), "昔の家の明かりの話")
            self.client.get(url)          # 2回目は保存したものを使う
            self.client.get(url)
        self.assertEqual(gen.call_count, 1)
        self.assertEqual(TalkTheme.objects.get(help_request=self.help_request).text, "昔の家の明かりの話")

    def test_完了したときも同じテーマのまま(self):
        with mock.patch.object(ai, "generate_talk_theme", return_value="昔の家の明かりの話"):
            self.client.get(reverse("student_session_active", args=[self.help_request.pk]))
        with mock.patch.object(ai, "generate_talk_theme", return_value="別のテーマ") as gen:
            self.client.post(reverse("complete_request", args=[self.help_request.pk]))
        gen.assert_not_called()
        self.assertEqual(TalkTheme.objects.get(help_request=self.help_request).text, "昔の家の明かりの話")

    def test_AIが使えないときは決まった文章(self):
        with mock.patch.object(ai, "generate_talk_theme", return_value=""):
            response = self.client.get(reverse("student_session_active", args=[self.help_request.pk]))
        self.assertContains(response, "明かり")   # 「電球」の依頼の決まった文章

    def test_引き受ける前の詳細画面ではAIを呼ばない(self):
        open_request = _create(self.senior, title="買い物をお願いしたいです")
        with mock.patch.object(ai, "generate_talk_theme") as gen:
            response = self.client.get(reverse("student_request_detail", args=[open_request.pk]))
        gen.assert_not_called()
        self.assertContains(response, "昔よく行ったお店")
        self.assertFalse(TalkTheme.objects.filter(help_request=open_request).exists())


# =====================================================================
# 2. 距離と空き時間で探す
# =====================================================================
class GeoTests(TestCase):
    def test_距離の計算(self):
        self.assertAlmostEqual(geo.distance_km(*TOKYO, *SHINJUKU), 6.1, delta=0.2)
        self.assertEqual(geo.distance_km(*TOKYO, *TOKYO), 0)

    def test_テスト中は住所検索に通信しない(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            self.assertIsNone(geo.geocode("東京都北区赤羽台1-7-11"))
        urlopen.assert_not_called()

    def test_国土地理院の答えから緯度経度を取り出す(self):
        body = json.dumps([{"geometry": {"coordinates": [139.72091, 35.77757], "type": "Point"},
                            "properties": {"title": "東京都北区赤羽台一丁目"}}])
        response = mock.MagicMock()
        response.__enter__.return_value = io.BytesIO(body.encode())
        geo._geocode_cached.cache_clear()
        with override_settings(TESTING=False), \
                mock.patch("urllib.request.urlopen", return_value=response) as urlopen:
            self.assertEqual(geo.geocode("東京都北区赤羽台1-7-11"), (35.77757, 139.72091))
        self.assertIn("msearch.gsi.go.jp", urlopen.call_args.args[0].full_url)
        geo._geocode_cached.cache_clear()

    def test_町名までに切り詰める(self):
        cases = {
            "東京都北区赤羽台1-2-3 ひまわり荘101": "東京都北区赤羽台",
            "東京都北区赤羽台１－２－３": "東京都北区赤羽台",          # 全角の数字・ハイフン
            "東京都北区赤羽台一丁目2番3号": "東京都北区赤羽台一丁目",
            "東京都北区赤羽台1丁目2-3": "東京都北区赤羽台1丁目",
            "東京都北区赤羽台三番地": "東京都北区赤羽台",
            "東京都北区赤羽台2の5": "東京都北区赤羽台",
            "東京都世田谷区": "東京都世田谷区",
            "": "",
        }
        for address, town in cases.items():
            with self.subTest(address=address):
                self.assertEqual(geo.town_only(address), town)

    def test_国土地理院には町名までしか送らない(self):
        with override_settings(TESTING=False), \
                mock.patch.object(geo, "_geocode_cached", return_value=AKABANE) as cached:
            geo.geocode("東京都北区赤羽台1-2-3 ひまわり荘101")
        cached.assert_called_once_with("東京都北区赤羽台")

    def test_距離は0点5km単位の目安(self):
        self.assertEqual(geo.rounded_km(0.0), 0.5)
        self.assertEqual(geo.rounded_km(0.3), 0.5)
        self.assertEqual(geo.rounded_km(0.51), 1.0)
        self.assertEqual(geo.rounded_km(2.2), 2.5)

    def test_見つからないときはNone(self):
        response = mock.MagicMock()
        response.__enter__.return_value = io.BytesIO(b"[]")
        geo._geocode_cached.cache_clear()
        with override_settings(TESTING=False), mock.patch("urllib.request.urlopen", return_value=response):
            self.assertIsNone(geo.geocode("そんな場所はない"))
        geo._geocode_cached.cache_clear()

    @override_settings(GEOCODING_ENABLED=False, TESTING=False)
    def test_GEOCODING_ENABLEDが0なら通信しない(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            self.assertIsNone(geo.geocode("東京都北区"))
        urlopen.assert_not_called()

    def test_おかしな条件は無視する(self):
        params = geo.search_params({"lat": "abc", "lng": "999", "km": "7", "date": "2026-99-01",
                                    "free_from": "25:00"})
        self.assertEqual((params["lat"], params["km"], params["date"], params["free_from"]),
                         (None, None, None, None))


class SaveRequestLocationTests(TestCase):
    def setUp(self):
        self.senior, _ = _make_users()
        self.client.force_login(self.senior)
        self.data = {
            "title": "電球の交換をお願いしたいです", "area": "東京都北区",
            "address": "東京都北区赤羽台1-2-3", "location_type": "entrance",
            "date": (timezone.localdate() + timedelta(days=3)).isoformat(),
            "start_time": "10:00", "end_time": "12:00",
        }

    def test_住所から緯度経度を求めて保存する(self):
        with mock.patch.object(geo, "geocode", side_effect=lambda text: AKABANE if "赤羽台" in text else None) as g:
            self.client.post(reverse("save_request"), self.data)
        r = HelpRequest.objects.get()
        self.assertEqual((r.latitude, r.longitude), AKABANE)
        self.assertEqual(g.call_args_list[0].args[0], "東京都北区赤羽台1-2-3")

    def test_住所で見つからなければ地域で求める(self):
        with mock.patch.object(geo, "geocode", side_effect=lambda text: TOKYO if text == "東京都北区" else None):
            self.client.post(reverse("save_request"), self.data)
        r = HelpRequest.objects.get()
        self.assertEqual((r.latitude, r.longitude), TOKYO)

    def test_見つからなくても依頼は保存される(self):
        with mock.patch.object(geo, "geocode", return_value=None):
            self.client.post(reverse("save_request"), self.data)
        r = HelpRequest.objects.get()
        self.assertEqual((r.latitude, r.longitude), (None, None))


class StudentSearchTests(TestCase):
    def setUp(self):
        self.senior, self.student = _make_users()
        self.client.force_login(self.student)
        self.near = _create(self.senior, title="近くのお願い", point=(AKABANE[0] + 0.003, AKABANE[1]))  # 約0.3km
        self.middle = _create(self.senior, title="少し遠いお願い", point=(AKABANE[0] + 0.02, AKABANE[1]))  # 約2.2km
        self.far = _create(self.senior, title="遠いお願い", point=TOKYO)                                   # 約11km
        self.unknown = _create(self.senior, title="場所不明のお願い")

    def _get(self, **params):
        return self.client.get(reverse("student_home"), params).content.decode()

    def test_条件がなければ全部出る(self):
        html = self._get()
        for title in ["近くのお願い", "少し遠いお願い", "遠いお願い", "場所不明のお願い"]:
            self.assertIn(title, html)

    def test_現在地から1km以内(self):
        html = self._get(lat=AKABANE[0], lng=AKABANE[1], km=1)
        self.assertIn("近くのお願い", html)
        self.assertIn("約0.5km", html)
        for title in ["少し遠いお願い", "遠いお願い", "場所不明のお願い"]:
            self.assertNotIn(title, html)

    def test_3km以内と近い順(self):
        html = self._get(lat=AKABANE[0], lng=AKABANE[1], km=3)
        self.assertLess(html.index("近くのお願い"), html.index("少し遠いお願い"))
        self.assertNotIn("<h3>遠いお願い</h3>", html)

    def test_距離を選ばなければ距離だけ表示して全部出す(self):
        html = self._get(lat=AKABANE[0], lng=AKABANE[1])
        self.assertIn("約0.5km", html)
        self.assertIn("場所不明のお願い", html)

    def test_大学や住所を入れて探す(self):
        with mock.patch.object(geo, "geocode", return_value=AKABANE) as g:
            html = self._get(near="東京都北区赤羽台1-7-11", km=1)
        g.assert_called_once_with("東京都北区赤羽台1-7-11")
        self.assertIn("近くのお願い", html)
        self.assertNotIn("少し遠いお願い", html)

    def test_場所が見つからなければ知らせる(self):
        with mock.patch.object(geo, "geocode", return_value=None):
            html = self._get(near="どこでもない場所", km=1)
        self.assertIn("の場所が見つかりませんでした", html)

    def test_空き時間に収まる依頼だけ(self):
        day = timezone.localdate() + timedelta(days=3)
        afternoon = _create(self.senior, title="午後のお願い", hour=14)
        html = self._get(date=day.isoformat(), free_from="13:00", free_to="17:00")
        self.assertIn("午後のお願い", html)
        self.assertNotIn("近くのお願い", html)        # 10時〜12時なので入らない
        html = self._get(date=day.isoformat(), free_from="10:00", free_to="11:00")
        self.assertNotIn("近くのお願い", html)        # 12時まで続くので収まらない
        html = self._get(date=(day + timedelta(days=1)).isoformat())
        self.assertNotIn("午後のお願い", html)        # 別の日
        afternoon.delete()

    def test_距離と空き時間を組み合わせる(self):
        day = timezone.localdate() + timedelta(days=3)
        html = self._get(lat=AKABANE[0], lng=AKABANE[1], km=1,
                         date=day.isoformat(), free_from="09:00", free_to="13:00")
        self.assertIn("近くのお願い", html)
        self.assertNotIn("少し遠いお願い", html)

    def test_画面に探す条件と現在地ボタンがある(self):
        html = self._get()
        self.assertIn('id="use-location"', html)
        self.assertIn('name="km" value="1"', html)
        self.assertIn('name="free_from"', html)
        self.assertIn("js/student_search.js", html)

    def test_出典と目安であることを表示する(self):
        html = self._get()
        self.assertIn("出典：国土地理院", html)
        self.assertIn("目安", html)

    def test_位置が分からない依頼は距離不明と出る(self):
        html = self._get(lat=AKABANE[0], lng=AKABANE[1])
        self.assertIn("距離不明", html)
        self.assertNotIn("距離不明", self._get())   # 基準の場所がなければ出さない

    def test_1kmで絞り込むときは丸める前の距離で判断する(self):
        # 約0.9km（表示は約1km）は入り、約1.1km（表示は約1.5km）は入らない
        _create(self.senior, title="0点9kmのお願い", point=(AKABANE[0] + 0.0081, AKABANE[1]))
        _create(self.senior, title="1点1kmのお願い", point=(AKABANE[0] + 0.0099, AKABANE[1]))
        html = self._get(lat=AKABANE[0], lng=AKABANE[1], km=1)
        self.assertIn("0点9kmのお願い", html)
        self.assertNotIn("1点1kmのお願い", html)

    def test_正確な位置は画面に出さない(self):
        html = self._get(lat=AKABANE[0], lng=AKABANE[1])
        self.assertNotIn(str(self.near.latitude), html)


# =====================================================================
# 4. 活動証明書
# =====================================================================
class GakuchikaCertificateTests(TestCase):
    def setUp(self):
        self.senior, self.student = _make_users()
        self.client.force_login(self.student)
        # 1件目: 到着・終了の記録あり（1.5時間）。2件目: 記録なし（予定の2時間で数える）
        self.first = _create(self.senior, title="電球の交換", days=-10,
                             status=HelpRequest.Status.DONE, helper=self.student)
        self.first.checked_in_at = self.first.start_at
        self.first.checked_out_at = self.first.start_at + timedelta(minutes=90)
        self.first.save()
        self.second = _create(self.senior, title="買い物", days=-3,
                              status=HelpRequest.Status.DONE, helper=self.student)
        Review.objects.create(help_request=self.second, reviewer=self.senior, rating=5)

    def test_証明書の項目(self):
        response = self.client.get(reverse("student_gakuchika"))
        today = timezone.localdate()
        self.assertContains(response, "山田太郎")
        self.assertContains(response, "東洋大学 3年")
        self.assertContains(response, f"KKN-{self.student.pk:05d}-{today:%Y%m%d}")
        self.assertContains(response, "学生証を運営が確認済み")
        self.assertContains(response, "安心講習 修了")
        first_day = timezone.localtime(self.first.start_at)
        self.assertContains(response, f"{first_day.year}年{first_day.month}月{first_day.day}日 〜")

    def test_活動時間は記録があれば記録の時間で数える(self):
        response = self.client.get(reverse("student_gakuchika"))
        self.assertEqual(response.context["total_hours"], 3.5)   # 1.5時間 ＋ 2時間

    def test_印刷ボタンと印刷用の指定がある(self):
        response = self.client.get(reverse("student_gakuchika"))
        self.assertContains(response, "window.print()")
        self.assertContains(response, "@media print")

    def test_まだ活動がなくても開ける(self):
        HelpRequest.objects.all().delete()
        response = self.client.get(reverse("student_gakuchika"))
        self.assertEqual(response.context["total_hours"], 0)
        self.assertContains(response, "まだ完了した活動がありません")


class SeniorAddressNoteTests(TestCase):
    def test_確認画面で町名までしか使わないことを説明する(self):
        senior, _ = _make_users()
        self.client.force_login(senior)
        with mock.patch("team_project.ai._call_ai_mop", return_value=None):
            response = self.client.post(reverse("confirm_request"), {"text": "明日の午前中に電球を替えてほしい"})
        self.assertContains(response, 'id="address-geo-note"')
        self.assertContains(response, "番地や建物名は送りません")


# =====================================================================
# 後で直すリスト（講習の文言・お願いの表示・不具合3つ）
# =====================================================================
class TrainingAndConfirmTextTests(TestCase):
    def test_講習Q2の選択肢(self):
        from .safety import TRAINING_QUIZ
        self.assertEqual(TRAINING_QUIZ[1]["choices"][1], "アプリのルールなので、お金は預からずに断る")
        self.assertEqual(TRAINING_QUIZ[1]["answer"], 1)   # 正解の番号は変わらない

    def test_確認画面の入力欄は枠いっぱいに広がる(self):
        senior, _ = _make_users()
        self.client.force_login(senior)
        with mock.patch("team_project.ai._call_ai_mop", return_value=None):
            response = self.client.post(reverse("confirm_request"), {"text": "公園でごみ拾いを手伝ってほしい"})
        self.assertContains(response, 'value="公園でごみ拾いを手伝ってほしい"')
        self.assertContains(response, 'form .rounded-xl > input:not([type="radio"])')

    def test_AIを使わないときも長いお願いを途中で切らない(self):
        text = "あ" * 60 + "をお願いしたい"
        with mock.patch("team_project.ai._call_ai_mop", return_value=None):
            self.assertEqual(ai.structure_request(text)["title"], text)          # 67文字そのまま
        with mock.patch("team_project.ai._call_ai_mop", return_value=None):
            self.assertEqual(len(ai.structure_request("い" * 150)["title"]), 100)  # 欄の上限まで


class ThankBeforeVisitTests(TestCase):
    """学生が来る前に「ありがとう」を押して、依頼が終わってしまわない"""

    def setUp(self):
        self.senior, self.student = _make_users()
        self.help_request = _create(self.senior, days=3, status=HelpRequest.Status.ACCEPTED,
                                    helper=self.student)
        self.url = reverse("elderly_review", args=[self.help_request.pk])
        self.client.force_login(self.senior)

    def _start_now(self):
        start = timezone.now() - timedelta(minutes=30)
        HelpRequest.objects.filter(pk=self.help_request.pk).update(start_at=start, end_at=start + timedelta(hours=2))

    def test_来る前は評価画面を開けず待機画面に戻る(self):
        response = self.client.get(self.url, follow=True)
        self.assertRedirects(response, reverse("elderly_request_status", args=[self.help_request.pk]))
        self.assertContains(response, "になったら、ここから「ありがとう」を送れます")

    def test_来る前に送っても完了にならない(self):
        self.client.post(self.url, {"rating": "5"})
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)
        self.assertFalse(Review.objects.exists())
        # 当日、学生は「着きました」を押せる（到着の報告は開始の60分前から）
        self._start_now()
        self.client.force_login(self.student)
        self.client.post(reverse("check_in", args=[self.help_request.pk]))
        self.help_request.refresh_from_db()
        self.assertIsNotNone(self.help_request.checked_in_at)

    def test_来る前はどの画面にもありがとうボタンが出ない(self):
        for name, args in [("elderly_home", []), ("my_requests", []),
                           ("elderly_request_status", [self.help_request.pk])]:
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, f'href="{self.url}"')
        self.assertContains(self.client.get(reverse("elderly_request_status", args=[self.help_request.pk])),
                            "になったら、ここから「ありがとう」を送れます")

    def test_開始の時刻を過ぎて学生が着いたら送れる(self):
        self._start_now()
        HelpRequest.objects.filter(pk=self.help_request.pk).update(checked_in_at=timezone.now())
        self.assertContains(self.client.get(reverse("elderly_home")), f'href="{self.url}"')
        self.client.post(self.url, {"rating": "5"})
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)

    def test_開始の時間を過ぎても学生が着くまでは送れない(self):
        # 前の仕様では送れたが、活動していない依頼が完了になるため、到着の記録を必要にした（B-01）
        self._start_now()
        self.assertNotContains(self.client.get(reverse("my_requests")), f'href="{self.url}"')
        self.client.post(self.url, {"rating": "4"})
        self.assertFalse(Review.objects.exists())
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)


class RequestDetailAccessTests(TestCase):
    """依頼の詳細は、学生だけ・募集中か自分が引き受けた依頼だけ"""

    def setUp(self):
        self.senior, self.student = _make_users()
        self.other_student = User.objects.create_user(username="other", password="pass")
        StudentProfile.objects.create(user=self.other_student, name="鈴木", university="他大学",
                                      training_completed_at=timezone.now(), id_verified=True)
        self.other_senior = User.objects.create_user(username="senior2", password="pass")
        SeniorProfile.objects.create(user=self.other_senior, name="田中", area="東京都北区")
        self.open_request = _create(self.senior, title="募集中のお願い")
        self.accepted = _create(self.senior, title="引き受け済みのお願い",
                                status=HelpRequest.Status.ACCEPTED, helper=self.student)

    def _detail(self, user, help_request):
        self.client.force_login(user)
        return self.client.get(reverse("student_request_detail", args=[help_request.pk]))

    def test_学生は募集中の依頼を見られる(self):
        self.assertContains(self._detail(self.other_student, self.open_request), "佐藤一郎")

    def test_自分が引き受けた依頼は見られる(self):
        self.assertContains(self._detail(self.student, self.accepted), "引き受け済みのお願い")

    def test_ほかの学生が引き受けた依頼は見られない(self):
        response = self._detail(self.other_student, self.accepted)
        self.assertRedirects(response, reverse("student_home"))

    def test_高齢者はほかの人の依頼の詳細を見られない(self):
        for help_request in [self.open_request, self.accepted]:
            with self.subTest(title=help_request.title):
                response = self._detail(self.other_senior, help_request)
                self.assertEqual(response.status_code, 302)
                self.assertNotIn("佐藤一郎", response.content.decode())

    def test_終わった依頼や取り消された依頼は見られない(self):
        for status in [HelpRequest.Status.DONE, HelpRequest.Status.CANCELED]:
            HelpRequest.objects.filter(pk=self.open_request.pk).update(status=status)
            with self.subTest(status=status):
                self.assertRedirects(self._detail(self.other_student, self.open_request),
                                     reverse("student_home"))

    def test_利用制限中の方の依頼は見られない(self):
        SeniorProfile.objects.filter(user=self.senior).update(is_restricted=True)
        self.assertRedirects(self._detail(self.other_student, self.open_request), reverse("student_home"))


class RestrictedRequesterAcceptTests(TestCase):
    def test_利用制限中の方の依頼はURLを直接送っても引き受けられない(self):
        senior, student = _make_users()
        SeniorProfile.objects.filter(user=senior).update(is_restricted=True)
        help_request = _create(senior)
        self.client.force_login(student)
        response = self.client.post(reverse("accept_request", args=[help_request.pk]), follow=True)
        self.assertContains(response, "この依頼は、現在引き受けられません。")
        help_request.refresh_from_db()
        self.assertEqual((help_request.status, help_request.helper), (HelpRequest.Status.OPEN, None))

    def test_制限が解けたら引き受けられる(self):
        senior, student = _make_users()
        help_request = _create(senior)
        self.client.force_login(student)
        self.client.post(reverse("accept_request", args=[help_request.pk]))
        help_request.refresh_from_db()
        self.assertEqual(help_request.helper, student)


class SearchEdgeCaseTests(TestCase):
    """検索条件のおかしな値・時間だけの指定"""

    def setUp(self):
        user = User.objects.create_user(username="edge", password="pass")
        StudentProfile.objects.create(user=user, name="学生", university="大学")
        tomorrow = timezone.localtime(timezone.now() + timedelta(days=1))
        start = tomorrow.replace(hour=14, minute=0, second=0, microsecond=0)
        HelpRequest.objects.create(title="午後の依頼", area="北区", start_at=start,
                                   end_at=start + timedelta(hours=1))
        self.client.force_login(user)

    def _home(self, **params):
        return self.client.get(reverse("student_home"), params)

    def test_時差つきの時間でもエラーにならない(self):
        self.assertEqual(self._home(date="2030-01-01", free_from="10:00+09:00").status_code, 200)

    def test_日にちがなくても時間帯で絞り込める(self):
        self.assertContains(self._home(free_from="13:00", free_to="16:00"), "午後の依頼")
        self.assertNotContains(self._home(free_to="12:00"), "午後の依頼")
        self.assertNotContains(self._home(free_from="15:00"), "午後の依頼")
