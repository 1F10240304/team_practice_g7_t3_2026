"""違和感レポートを、活動の完了とは別に送れることのテスト（B-24）

時刻の模擬と準備データは test_completion.py と同じものを使う。
"""
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from . import safety, views
from .models import Cancellation, HelpRequest, SafetyReport, SeniorProfile, StudentProfile, TalkTheme
from .test_completion import REPORT, START, CompletionTestBase, Status, frozen

User = get_user_model()
NOTE = "ひみつの報告メモ"
UNSAFE = {"level": "unsafe", "note": NOTE}


class SafetyReportTestBase(CompletionTestBase):
    def setUp(self):
        super().setUp()
        self.url = reverse("safety_report", args=[self.activity.pk])

    def _report(self, user=None, data=UNSAFE, **delta):
        return self._post(user or self.student, "safety_report", data, **delta)

    def _restricted(self):
        return SeniorProfile.objects.get(user=self.senior).is_restricted


class IndependentReportTests(SafetyReportTestBase):
    """依頼の進み具合に関係なく送れて、依頼や実績には何も影響しない"""

    def assertOnlyReported(self, before):
        """報告だけが保存され、依頼・実績・解禁・証明書・メールは変わらない"""
        report = SafetyReport.objects.get()
        self.assertEqual((report.help_request, report.reporter, report.target, report.level, report.note),
                         (self.activity, self.student, self.senior, "unsafe", NOTE))
        self.assertEqual(HelpRequest.objects.filter(pk=self.activity.pk).values().get(), before)
        self.assertFalse(TalkTheme.objects.exists())
        self.assertEqual(mail.outbox, [])
        self.assertEqual(views._student_stats(self.student)["done_count"], 0)
        self.assertFalse(safety.indoor_unlocked(self.student))
        certificate = self._get(self.student, "student_gakuchika", hours=3)
        self.assertEqual(certificate.context["done_count"], 0)
        self.assertNotContains(certificate, "庭の草むしり")

    def test_完了する前はいつでも送れて依頼は変わらない(self):
        cases = [
            ("引き受け直後", {"days": -7}, {}),
            ("開始前", {"minutes": -1}, {}),
            ("到着報告前", {"minutes": 30}, {}),
            ("到着後の開始前", {"minutes": -10}, {"checked_in_at": START}),
            ("活動中", {"minutes": 30}, {"checked_in_at": START}),
            ("高齢者が取り消したあと", {"minutes": -10}, {"status": Status.CANCELED}),
        ]
        for label, delta, fields in cases:
            with self.subTest(label):
                SafetyReport.objects.all().delete()
                self._set(status=Status.ACCEPTED, checked_in_at=None)
                self._set(**fields)
                before = HelpRequest.objects.filter(pk=self.activity.pk).values().get()
                response = self._report(**delta)
                self.assertRedirects(response, self.url)
                self.assertContains(response, "運営に送りました")
                self.assertOnlyReported(before)

    def test_完了したあとも送れて完了の記録は変わらない(self):
        self._check_in()
        self._post(self.student, "complete_request", minutes=60)
        before = HelpRequest.objects.filter(pk=self.activity.pk).values().get()
        self._report(hours=3)
        self.assertEqual(SafetyReport.objects.get().level, "unsafe")
        self.assertEqual(HelpRequest.objects.filter(pk=self.activity.pk).values().get(), before)
        self.assertEqual(len(mail.outbox), 1)  # 完了したときの1通だけ
        self.assertEqual(views._student_stats(self.student)["done_count"], 1)

    def test_自分でキャンセルしたあとも送れて依頼は募集中のまま(self):
        self._post(self.student, "student_release_request", days=-1)
        self._report(days=-1)
        self.assertEqual(SafetyReport.objects.get().reporter, self.student)
        self.activity.refresh_from_db()
        self.assertEqual((self.activity.status, self.activity.helper), (Status.OPEN, None))

        # 次の学生が引き受けたあとでも、前の学生の報告は依頼した方についてのもの
        self._set(status=Status.ACCEPTED, helper=self.other)
        self._report(data={"level": "caution", "note": "追記"}, days=-1)
        self.assertEqual(SafetyReport.objects.get().target, self.senior)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.helper, self.other)

    def test_報告のあとも開始と到着の条件を満たすまで完了にできない(self):
        self._report(days=-7)
        self._complete_by_all_routes(days=-7)
        self._complete_by_all_routes(minutes=30)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, Status.ACCEPTED)

    def test_報告のあとに正規の完了報告もできる(self):
        self._report(minutes=-10)
        self._check_in()
        self._post(self.student, "student_review", {"learning_memo": "学びました", **UNSAFE}, minutes=60)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, Status.DONE)
        self.assertEqual(SafetyReport.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_内容がなければ送れない(self):
        for data in [{}, {"level": "unsafe", "note": "  "}, {"level": "safe", "note": "x"},
                     {"level": "bad", "note": "x"}]:
            with self.subTest(data=data):
                self.assertEqual(self._report(data=data).status_code, 200)
                self.assertFalse(SafetyReport.objects.exists())


class ReportPermissionTests(SafetyReportTestBase):
    """引き受けた（引き受けていた）学生だけが送れる"""

    def test_ログインしていないと送れない(self):
        with frozen():
            for response in [self.client.get(self.url), self.client.post(self.url, UNSAFE)]:
                self.assertRedirects(response, f"{reverse('login')}?next={self.url}")
        self.assertFalse(SafetyReport.objects.exists())

    def test_無関係な学生は開くことも送ることもできない(self):
        for status, helper in [(Status.ACCEPTED, self.student), (Status.OPEN, None),
                               (Status.DONE, self.student), (Status.CANCELED, self.student)]:
            with self.subTest(status=status):
                self._set(status=status, helper=helper)
                self.assertEqual(self._report(self.other).status_code, 404)
                self.assertEqual(self._get(self.other, "safety_report", self.activity.pk).status_code, 404)
        self.assertFalse(SafetyReport.objects.exists())

    def test_ほかの依頼をキャンセルした学生は送れない(self):
        Cancellation.objects.create(student=self.other, help_request=self.indoor)
        self.assertEqual(self._report(self.other).status_code, 404)

    def test_別の学生がキャンセルした依頼でも無関係な学生は送れない(self):
        self._post(self.student, "student_release_request", days=-1)
        self.assertEqual(self._report(self.other, days=-1).status_code, 404)

    def test_引き受ける前の依頼には送れない(self):
        self.assertEqual(self._post(self.student, "safety_report", UNSAFE).status_code, 200)
        with frozen():
            url = reverse("safety_report", args=[self.indoor.pk])
            self.assertEqual(self.client.post(url, UNSAFE).status_code, 404)

    def test_高齢者や役割のない人は送れない(self):
        nobody = User.objects.create_user(username="nobody", password="pass")
        for user in [self.senior, nobody]:
            with self.subTest(user=user.username):
                self._report(user)
                self.assertFalse(SafetyReport.objects.exists())

    def test_報告者と相手はリクエストから変えられない(self):
        self._report(data={**UNSAFE, "reporter": self.other.pk, "target": self.other.pk,
                           "help_request": self.indoor.pk})
        report = SafetyReport.objects.get()
        self.assertEqual((report.reporter, report.target, report.help_request),
                         (self.student, self.senior, self.activity))

    def test_依頼した方が分からない古い依頼には送れない(self):
        self._set(requester=None)
        self.assertEqual(self._report().status_code, 404)
        # 開けない画面への入り口も出さない
        for name in ["student_request_detail", "student_session_active", "chat", "student_release_request"]:
            with self.subTest(name=name):
                response = self._get(self.student, name, self.activity.pk)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, f'href="{self.url}"')


class ReportPrivacyTests(SafetyReportTestBase):
    """内容は運営だけが見られる。相手には、報告があったことも伝わらない"""

    def test_高齢者の画面は報告の前後で変わらない(self):
        # 高齢者が開けるすべての画面を、報告の前後で比べる
        pages = [("elderly_home", []), ("my_requests", []), ("elderly_history", []), ("senior_mypage", []),
                 ("elderly_request_status", [self.activity.pk]), ("chat", [self.activity.pk]),
                 ("cancel_request", [self.activity.pk])]

        def read():
            html = {}
            for name, args in pages:
                response = self._get(self.senior, name, *args, minutes=-10)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, NOTE)
                self.assertNotContains(response, self.url)
                html[name] = [line for line in response.content.decode().splitlines()
                              if "csrfmiddlewaretoken" not in line]
            return html

        before = read()
        self._report(minutes=-10)
        self.assertEqual(read(), before)

    def test_次の学生には報告があったことだけ伝わる(self):
        self._report(days=-1)
        response = self._get(self.other, "student_request_detail", self.indoor.pk, days=-1)
        self.assertContains(response, "「配慮が必要」という報告があります")
        self.assertNotContains(response, NOTE)
        self.assertNotContains(response, "山田太郎")

    def test_運営は管理画面で内容と依頼の状態を見られる(self):
        self._report(days=-7)
        admin_user = User.objects.create_superuser(username="admin", password="pass")
        with frozen():
            self.client.force_login(admin_user)
            response = self.client.get(reverse("admin:team_project_safetyreport_changelist"))
        for text in [NOTE, "庭の草むしり", "引き受け済み", "危険や強い違和感を感じた"]:
            self.assertContains(response, text)

    def test_運営でない人は管理画面で見られない(self):
        self._report()
        for user in [self.student, self.senior]:
            with frozen():
                self.client.force_login(user)
                response = self.client.get(reverse("admin:team_project_safetyreport_changelist"))
                self.assertEqual(response.status_code, 302)


class DuplicateReportTests(SafetyReportTestBase):
    """送り直しで利用制限が不当にかからず、前の報告も失われない"""

    def _history(self):
        return list(LogEntry.objects.order_by("pk").values_list("change_message", flat=True))

    def test_同じ学生が何度送っても1件で制限されない(self):
        for i in range(5):
            self._report(data={"level": "unsafe", "note": f"{i}回目"}, minutes=i)
        self.assertEqual(SafetyReport.objects.get().note, "4回目")
        self.assertFalse(self._restricted())

    def test_同じ学生が別の依頼で送っても1人と数える(self):
        self._report()
        safety.save_report(self.indoor, self.student, self.senior, "unsafe", "別の日")
        self.assertFalse(self._restricted())

    def test_違う学生2人の報告で制限される基準は変わらない(self):
        self._report(days=-7)
        self.assertFalse(self._restricted())
        safety.save_report(self.indoor, self.other, self.senior, "caution", "b")
        self.assertTrue(self._restricted())

    def test_運営が解除したあと同じ報告の送り直しでは制限に戻らない(self):
        self._check_in()
        self._report()
        safety.save_report(self.indoor, self.other, self.senior, "caution", "b")
        SeniorProfile.objects.update(is_restricted=False)  # 運営が確認して解除した
        self._report(data={"level": "caution", "note": "書き直し"}, minutes=5)
        self._post(self.student, "student_review",
                   {"learning_memo": "学び", "level": "caution", "note": "書き直し"}, minutes=60)
        self.assertFalse(self._restricted())

        # 新しい学生からの報告があれば、これまでどおり制限する
        third = User.objects.create_user(username="third", password="pass")
        safety.save_report(self.activity, third, self.senior, "unsafe", "c")
        self.assertTrue(self._restricted())

    def test_問題なしから変えたときは新しい報告として数える(self):
        safety.save_report(self.indoor, self.other, self.senior, "caution", "b")
        safety.save_report(self.activity, self.student, self.senior, "safe")
        self.assertFalse(self._restricted())
        self._report()
        self.assertTrue(self._restricted())

    def test_完了報告で問題なしに変えても前の報告が運営に残る(self):
        self._report(minutes=-10)
        self._check_in()
        self._post(self.student, "student_review", REPORT, minutes=60)
        report = SafetyReport.objects.get()
        self.assertEqual(report.level, "safe")
        self.assertEqual(report.created_at, START + timezone.timedelta(minutes=60))
        self.assertEqual(len(self._history()), 1)
        self.assertIn("危険や強い違和感を感じた", self._history()[0])
        self.assertIn(NOTE, self._history()[0])

        admin_user = User.objects.create_superuser(username="admin", password="pass")
        with frozen(hours=2):
            self.client.force_login(admin_user)
            response = self.client.get(reverse("admin:team_project_safetyreport_history", args=[report.pk]))
        self.assertContains(response, NOTE)

    def test_同じ内容の送り直しでは何も変わらない(self):
        self._report(minutes=0)
        self._report(minutes=30)
        self.assertEqual(SafetyReport.objects.get().created_at, START)
        self.assertEqual(self._history(), [])


class ReportLinkTests(SafetyReportTestBase):
    """報告の入り口と、画面の案内"""

    def assertLinked(self, response, linked=True):
        check = self.assertContains if linked else self.assertNotContains
        check(response, f'href="{self.url}"')

    def test_詳細_活動中_チャットから開ける(self):
        for name in ["student_request_detail", "student_session_active", "chat"]:
            with self.subTest(name=name):
                self.assertLinked(self._get(self.student, name, self.activity.pk, days=-7))

    def test_完了したあとも詳細とチャットと一覧から開ける(self):
        self._set(status=Status.DONE)
        for name in ["student_request_detail", "chat"]:
            with self.subTest(name=name):
                self.assertLinked(self._get(self.student, name, self.activity.pk, hours=3))
        with frozen(hours=3):
            self.assertLinked(self.client.get(reverse("student_home") + "?tab=accepted"))

    def test_取り消されたときとキャンセルしたときも入り口がある(self):
        self._set(status=Status.CANCELED)
        self.assertLinked(self._get(self.student, "student_home", days=-1))
        self._set(status=Status.ACCEPTED)
        self.assertLinked(self._get(self.student, "student_release_request", self.activity.pk, days=-1))
        self.assertLinked(self._post(self.student, "student_release_request", days=-1))  # 終わったあとのお知らせ
        self.assertLinked(self._get(self.student, "student_request_detail", self.activity.pk, days=-1))

    def test_無関係な学生には入り口が出ない(self):
        self._set(status=Status.OPEN, helper=None)
        self.assertLinked(self._get(self.other, "student_request_detail", self.activity.pk, days=-1), False)

    def test_報告画面に緊急時と非公開の案内がある(self):
        with override_settings(SUPPORT_CONTACT="電話 03-0000-0000"):
            response = self._get(self.student, "safety_report", self.activity.pk)
        for text in ["110番", "119番", "電話 03-0000-0000", "すぐに対応できるとはかぎりません",
                     "依頼した方には表示されません", "依頼は完了にもキャンセルにもなりません"]:
            self.assertContains(response, text)
        self.assertNotContains(response, "問題なく安全だった")

    def test_送ったあとは内容を閉じて表示する(self):
        self._report()
        response = self._get(self.student, "safety_report", self.activity.pk, minutes=1)
        self.assertContains(response, "6/3 10:00 に送りました")
        self.assertContains(response, "<details")
        self.assertNotContains(response, "<details open")
