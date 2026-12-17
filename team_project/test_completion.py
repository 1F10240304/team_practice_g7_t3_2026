"""到着報告と完了の条件のテスト（B-01: 活動せずに完了できない / B-02: 早すぎる到着報告はできない）

時刻は frozen() で模擬するので、実際に時間がたつのを待たない。
AI・住所検索は settings.TESTING で止まり、メールはテスト用の送信箱（mail.outbox）に入る。
"""
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import safety, views
from .models import HelpRequest, Review, SafetyReport, SeniorProfile, StudentProfile, TalkTheme

User = get_user_model()

Status = HelpRequest.Status
# 依頼の開始（日本時間 2030/6/3 10:00〜12:00）
START = timezone.make_aware(datetime(2030, 6, 3, 10, 0))
REPORT = {"learning_memo": "学びました", "level": "safe"}


def frozen(**delta):
    """今の時刻を「依頼の開始 + delta」にする。例: frozen(minutes=-61) は開始61分前"""
    return mock.patch("django.utils.timezone.now", return_value=START + timedelta(**delta))


class CompletionTestBase(TestCase):
    """引き受け済みの外の依頼（activity）と、募集中の家の中の依頼（indoor）を用意する"""

    def setUp(self):
        # 期限切れのログインにならないように、アカウントも模擬した時刻で作る
        with frozen(days=-7):
            self.student = User.objects.create_user(username="student", password="pass")
            StudentProfile.objects.create(
                user=self.student, name="山田太郎", university="東洋大学 3年",
                training_completed_at=timezone.now(), id_verified=True)
            self.other = User.objects.create_user(username="other", password="pass")
            StudentProfile.objects.create(
                user=self.other, name="鈴木", university="他大学",
                training_completed_at=timezone.now(), id_verified=True)
            self.senior = User.objects.create_user(username="senior", password="pass")
            SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区",
                                         family_email="family@example.com")
            self.activity = self._create("庭の草むしり", HelpRequest.LocationType.OUTDOOR,
                                         status=Status.ACCEPTED, helper=self.student)
            self.indoor = self._create("電球の交換", HelpRequest.LocationType.INDOOR)

    def _create(self, title, location_type, **kwargs):
        return HelpRequest.objects.create(
            title=title, area="東京都北区", requester=self.senior, location_type=location_type,
            start_at=START, end_at=START + timedelta(hours=2), **kwargs)

    def _set(self, **fields):
        HelpRequest.objects.filter(pk=self.activity.pk).update(**fields)

    def _post(self, user, name, data=None, **delta):
        """指定した時刻に user が POST する（完了メールも送られるように on_commit を実行する）"""
        with frozen(**delta), self.captureOnCommitCallbacks(execute=True):
            self.client.force_login(user)
            return self.client.post(reverse(name, args=[self.activity.pk]), data or {}, follow=True)

    def _get(self, user, name, *args, **delta):
        with frozen(**delta):
            self.client.force_login(user)
            return self.client.get(reverse(name, args=args), follow=True)

    def _check_in(self, user=None, **delta):
        return self._post(user or self.student, "check_in", **delta)

    def _complete_by_all_routes(self, **delta):
        """依頼を完了にできるすべての入り口へ直接 POST する"""
        return {
            "student_review": self._post(self.student, "student_review", REPORT, **delta),
            "complete_request": self._post(self.student, "complete_request", **delta),
            "elderly_review": self._post(self.senior, "elderly_review", {"rating": "5"}, **delta),
        }

    def assertNotCompleted(self, status=Status.ACCEPTED):
        """完了になっておらず、完了で動く機能にも影響が出ていない"""
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, status)
        self.assertEqual(self.activity.learning_memo, "")
        self.assertIsNone(self.activity.checked_out_at)
        self.assertFalse(Review.objects.exists())
        self.assertFalse(SafetyReport.objects.exists())
        self.assertEqual(mail.outbox, [])                                      # ご家族へのメール
        self.assertEqual(views._student_stats(self.student)["done_count"], 0)  # 活動実績
        self.assertFalse(safety.indoor_unlocked(self.student))                 # 家の中の解禁
        certificate = self._get(self.student, "student_gakuchika", hours=3)    # 活動証明書
        self.assertEqual(certificate.context["done_count"], 0)
        self.assertEqual(certificate.context["total_hours"], 0)
        self.assertNotContains(certificate, "庭の草むしり")


class CheckInWindowTests(CompletionTestBase):
    """B-02: 到着報告は、開始の60分前から"""

    def assertCheckedIn(self, expected):
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.checked_in_at, expected)

    def test_開始7日前は到着報告できず理由が出る(self):
        response = self._check_in(days=-7)
        self.assertCheckedIn(None)
        self.assertRedirects(response, reverse("student_session_active", args=[self.activity.pk]))
        self.assertContains(response, "開始の60分前（6/3 09:00）から")

    def test_開始61分前は到着報告できない(self):
        self._check_in(minutes=-61)
        self.assertCheckedIn(None)

    def test_開始60分前の1秒前は到着報告できない(self):
        self._check_in(minutes=-60, seconds=-1)
        self.assertCheckedIn(None)

    def test_開始60分前ちょうどから到着報告できる(self):
        self._check_in(minutes=-60)
        self.assertCheckedIn(START - timedelta(minutes=60))

    def test_開始時刻と開始後も到着報告できる(self):
        for minutes in [0, 30, 150]:  # 150分後は終わりの時間のあと（押し忘れ）
            with self.subTest(minutes=minutes):
                self._set(checked_in_at=None)
                self._check_in(minutes=minutes)
                self.assertCheckedIn(START + timedelta(minutes=minutes))

    def test_ログインしていないと到着報告できない(self):
        url = reverse("check_in", args=[self.activity.pk])
        with frozen():
            self.assertRedirects(self.client.post(url), f"{reverse('login')}?next={url}")
        self.assertCheckedIn(None)

    def test_担当の学生以外は到着報告できない(self):
        self.assertEqual(self._check_in(self.other).status_code, 404)
        self._check_in(self.senior)
        self.assertCheckedIn(None)

    def test_取り消し済み_完了済み_募集中の依頼には到着報告できない(self):
        for status, helper in [(Status.CANCELED, self.student), (Status.DONE, self.student),
                               (Status.OPEN, None)]:
            with self.subTest(status=status):
                self._set(status=status, helper=helper)
                self._check_in()
                self.assertCheckedIn(None)
                self.activity.refresh_from_db()
                self.assertEqual(self.activity.status, status)

    def test_二度押しても最初の到着時刻が残る(self):
        self._check_in(minutes=-10)
        self._check_in(minutes=20)
        self.assertCheckedIn(START - timedelta(minutes=10))

    def test_早すぎる到着報告のあとも高齢者は取り消せる(self):
        self._check_in(days=-7)
        self._post(self.senior, "cancel_request", {"helper": self.student.pk}, days=-6)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, Status.CANCELED)


class CompletionGuardTests(CompletionTestBase):
    """B-01: 開始の時刻を過ぎて、到着の記録があるときだけ完了にできる"""

    def test_開始前はどの入り口からも完了にできない(self):
        for delta in [{"days": -7}, {"minutes": -1}]:
            with self.subTest(**delta):
                self._complete_by_all_routes(**delta)
                self.assertNotCompleted()

    def test_開始後でも到着の記録がなければ完了にできない(self):
        self._complete_by_all_routes(minutes=30)
        self.assertNotCompleted()

    def test_到着済みでも開始の時刻までは完了にできない(self):
        self._check_in(minutes=-30)
        self._complete_by_all_routes(minutes=-1)
        self.assertNotCompleted()

    def test_取り消し済みの依頼は完了にできない(self):
        self._set(status=Status.CANCELED, checked_in_at=START)
        self._complete_by_all_routes(minutes=30)
        self.assertNotCompleted(status=Status.CANCELED)

    def test_担当の学生がいない依頼は完了にできない(self):
        for status in [Status.OPEN, Status.ACCEPTED]:
            with self.subTest(status=status):
                self._set(status=status, helper=None, checked_in_at=START)
                self._complete_by_all_routes(minutes=30)
                self.assertNotCompleted(status=status)

    def test_担当の学生以外は完了にできない(self):
        self._check_in()
        for name, data in [("student_review", REPORT), ("complete_request", {})]:
            with self.subTest(name=name):
                self.assertEqual(self._post(self.other, name, data, minutes=30).status_code, 404)
                self.assertNotCompleted()

    def test_依頼した本人以外の高齢者は評価で完了にできない(self):
        self._check_in()
        stranger = User.objects.create_user(username="stranger", password="pass")
        SeniorProfile.objects.create(user=stranger, name="田中", area="東京都北区")
        response = self._post(stranger, "elderly_review", {"rating": "5"}, minutes=30)
        self.assertEqual(response.status_code, 404)
        self.assertNotCompleted()

    def test_完了を断られた学生は家の中の依頼を引き受けられない(self):
        self._complete_by_all_routes(days=-7)
        with frozen(days=-7):
            self.client.force_login(self.student)
            self.client.post(reverse("accept_request", args=[self.indoor.pk]))
        self.indoor.refresh_from_db()
        self.assertEqual((self.indoor.status, self.indoor.helper), (Status.OPEN, None))


class CompletionFlowTests(CompletionTestBase):
    """条件を満たせば、これまでどおり完了・評価・実績・証明書・メールが動く"""

    def assertCompleted(self):
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, Status.DONE)
        self.assertTrue(TalkTheme.objects.filter(help_request=self.activity).exists())
        self.assertEqual([m.to for m in mail.outbox], [["family@example.com"]])
        self.assertEqual(views._student_stats(self.student)["done_count"], 1)
        self.assertTrue(safety.indoor_unlocked(self.student))
        self.assertContains(self._get(self.student, "student_gakuchika", hours=3), "庭の草むしり")

    def test_到着から完了報告_相互評価まで通せる(self):
        self._check_in(minutes=-10)
        self._post(self.student, "check_out", minutes=60)
        self._post(self.student, "student_review", REPORT, minutes=61)
        self.assertCompleted()
        self.assertEqual(self.activity.learning_memo, "学びました")
        self.assertEqual(self.activity.checked_out_at, START + timedelta(minutes=60))
        self.assertIn("到着 06/03 09:50 ／ 終了 11:00", mail.outbox[0].body)

        # 完了したあとに、お互いを評価できる（メールは増えない）
        self._post(self.senior, "elderly_review", {"rating": "5"}, hours=3)
        self._post(self.student, "student_thanks", {"rating": "4"}, hours=3)
        self.assertEqual(set(Review.objects.values_list("reviewer", "rating")),
                         {(self.senior.pk, 5), (self.student.pk, 4)})
        self.assertEqual(len(mail.outbox), 1)

        # 家の中の依頼を引き受けられるようになる
        with frozen(minutes=62):
            self.client.force_login(self.student)
            self.client.post(reverse("accept_request", args=[self.indoor.pk]))
        self.indoor.refresh_from_db()
        self.assertEqual(self.indoor.helper, self.student)

    def test_開始の時刻ちょうどから完了にできる(self):
        self._check_in(minutes=-30)
        self._post(self.student, "student_review", REPORT)
        self.assertCompleted()
        self.assertEqual(self.activity.checked_out_at, START)  # 終了の押し忘れは報告の時刻で補う

    def test_高齢者の評価で完了にできる(self):
        self._check_in()
        self._post(self.senior, "elderly_review", {"rating": "5"}, minutes=60)
        self.assertCompleted()
        self.assertEqual(Review.objects.get().rating, 5)

    def test_前のURLからも条件を満たせば完了にできる(self):
        self._check_in()
        self._post(self.student, "complete_request", minutes=60)
        self.assertCompleted()

    def test_到着の記録がない昔の完了済みの依頼も評価とメモの書き直しができる(self):
        self._set(status=Status.DONE)
        self._post(self.senior, "elderly_review", {"rating": "5"}, hours=3)
        self._post(self.student, "student_thanks", {"rating": "4"}, hours=3)
        self._post(self.student, "student_review", REPORT, hours=3)
        self.activity.refresh_from_db()
        self.assertEqual(Review.objects.count(), 2)
        self.assertEqual(self.activity.learning_memo, "学びました")
        self.assertEqual(mail.outbox, [])


class CompletionRaceTests(CompletionTestBase):
    """条件を確かめてから保存するまで（AIの応答待ち）に状態が変わっても、条件を破って完了にしない"""

    def setUp(self):
        super().setUp()
        self._check_in()

    def _complete_while(self, changes, name, user, data):
        def change_then_theme(help_request):
            HelpRequest.objects.filter(pk=help_request.pk).update(**changes)

        with mock.patch.object(views, "_saved_talk_theme", side_effect=change_then_theme):
            return self._post(user, name, data, minutes=30)

    def _routes(self):
        return [("student_review", self.student, REPORT), ("complete_request", self.student, {}),
                ("elderly_review", self.senior, {"rating": "5"})]

    def test_途中で取り消されたら完了にしない(self):
        for name, user, data in self._routes():
            with self.subTest(name=name):
                self._set(status=Status.ACCEPTED)
                self._complete_while({"status": Status.CANCELED}, name, user, data)
                self.assertNotCompleted(status=Status.CANCELED)

    def test_途中で学生が外れたら完了にしない(self):
        for name, user, data in self._routes():
            with self.subTest(name=name):
                self._set(status=Status.ACCEPTED, helper=self.student, checked_in_at=START)
                self._complete_while({"status": Status.OPEN, "helper": None, "checked_in_at": None},
                                     name, user, data)
                self.assertNotCompleted(status=Status.OPEN)
                self.assertIsNone(self.activity.helper)

    def test_相手が先に完了にしていたら評価とメモは残りメールは増えない(self):
        self._complete_while({"status": Status.DONE}, "elderly_review", self.senior, {"rating": "5"})
        self.assertEqual(Review.objects.get().rating, 5)
        self._set(status=Status.ACCEPTED)
        self._complete_while({"status": Status.DONE}, "student_review", self.student, REPORT)
        self.activity.refresh_from_db()
        self.assertEqual((self.activity.status, self.activity.learning_memo), (Status.DONE, "学びました"))
        self.assertEqual(mail.outbox, [])


class GuidanceTests(CompletionTestBase):
    """操作できないときは、ボタンの代わりに理由と次にすることを伝える"""

    def setUp(self):
        super().setUp()
        self.review_url = reverse("student_review", args=[self.activity.pk])
        self.check_in_url = reverse("check_in", args=[self.activity.pk])
        self.thank_url = reverse("elderly_review", args=[self.activity.pk])

    def _active(self, **delta):
        return self._get(self.student, "student_session_active", self.activity.pk, **delta)

    def test_早すぎるときは到着も完了も押せず理由が出る(self):
        response = self._active(days=-7)
        self.assertNotContains(response, f'action="{self.check_in_url}"')
        self.assertNotContains(response, f'href="{self.review_url}"')
        self.assertContains(response, "開始の60分前（6/3 09:00）から")
        self.assertContains(response, "開始の時刻（6/3 10:00）を過ぎてから")

    def test_60分前からは到着だけ押せる(self):
        response = self._active(minutes=-60)
        self.assertContains(response, f'action="{self.check_in_url}"')
        self.assertNotContains(response, f'href="{self.review_url}"')

    def test_開始後は先に到着を押すように案内する(self):
        response = self._active(minutes=10)
        self.assertNotContains(response, f'href="{self.review_url}"')
        self.assertContains(response, "先に「着きました」を押してください")

    def test_到着して開始の時刻を過ぎたら完了報告へ進める(self):
        self._check_in()
        self.assertContains(self._active(minutes=10), f'href="{self.review_url}"')

    def test_完了報告の画面を直接開いても理由が出る(self):
        response = self._get(self.student, "student_review", self.activity.pk, minutes=10)
        self.assertRedirects(response, reverse("student_session_active", args=[self.activity.pk]))
        self.assertContains(response, "先に「着きました」を押してください")

    def test_引き受けた依頼の一覧では完了できるときだけ完了報告が出る(self):
        def accepted_tab():
            with frozen(minutes=10):
                self.client.force_login(self.student)
                return self.client.get(reverse("student_home") + "?tab=accepted")

        self.assertNotContains(accepted_tab(), f'href="{self.review_url}"')
        self._check_in()
        self.assertContains(accepted_tab(), f'href="{self.review_url}"')

    def test_高齢者には時間の前と到着の前で違う案内が出る(self):
        def status(**delta):
            return self._get(self.senior, "elderly_request_status", self.activity.pk, **delta)

        self._set(checked_in_at=START - timedelta(minutes=30))
        self.assertContains(status(minutes=-10), "お願いの時間（6/3 10:00）になったら")
        self._set(checked_in_at=None)
        response = status(minutes=10)
        self.assertContains(response, "学生さんに「着きました」のボタンを押してもらって")
        self.assertNotContains(response, f'href="{self.thank_url}"')
        self._set(checked_in_at=START)
        self.assertContains(status(minutes=10), f'href="{self.thank_url}"')


class QuickVerificationFlowTests(CompletionTestBase):
    """共有URLでの動作確認: 1分後に始まる依頼を作れば、画面の操作だけで短時間に最後まで通せる"""

    def test_依頼の作成から相互評価まで数分で通せる(self):
        def post(user, name, *args, data=None, **delta):
            with frozen(**delta):
                self.client.force_login(user)
                return self.client.post(reverse(name, args=args), data or {}, follow=True)

        post(self.senior, "save_request", minutes=-1, data={
            "title": "動作確認のお願い", "area": "東京都北区", "address": "東京都北区赤羽台1-2-3",
            "location_type": "entrance", "date": "2030-06-03",
            "start_time": "10:00", "end_time": "10:30"})
        pk = HelpRequest.objects.get(title="動作確認のお願い").pk
        post(self.student, "accept_request", pk, seconds=-50)
        post(self.student, "check_in", pk, seconds=-40)      # 開始の前でも、60分以内なら到着できる
        post(self.student, "check_out", pk, seconds=10)
        post(self.student, "student_review", pk, data=REPORT, seconds=20)
        post(self.senior, "elderly_review", pk, data={"rating": "5"}, seconds=30)
        post(self.student, "student_thanks", pk, data={"rating": "5"}, seconds=40)
        self.assertEqual(HelpRequest.objects.get(pk=pk).status, Status.DONE)
        self.assertEqual(Review.objects.filter(help_request=pk).count(), 2)
