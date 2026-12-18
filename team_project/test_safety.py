"""安心・安全のしくみのテスト（講習・学生証・家の中の依頼の解禁・安全チェック・違和感レポート・家族への報告）"""
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import safety
from .forms import StudentIdRejectForm
from .models import HelpRequest, SafetyReport, SeniorProfile, StudentProfile

User = get_user_model()


class SafetyTestBase(TestCase):
    """学生（準備がまだ）・高齢者・募集中の依頼（玄関先と家の中）を用意する"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        self.profile = StudentProfile.objects.create(
            user=self.student, name="山田太郎", university="東洋大学 3年")
        self.senior = User.objects.create_user(username="senior", password="pass")
        self.senior_profile = SeniorProfile.objects.create(
            user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now() + timedelta(hours=1)
        self.entrance = self._request("荷物の受け取り", HelpRequest.LocationType.ENTRANCE, start)
        self.indoor = self._request("電球の交換", HelpRequest.LocationType.INDOOR, start)
        self.client.force_login(self.student)

    def _request(self, title, location_type, start, **kwargs):
        return HelpRequest.objects.create(
            title=title, area="東京都北区", requester=self.senior, location_type=location_type,
            start_at=start, end_at=start + timedelta(hours=2), **kwargs)

    def _make_ready(self):
        """講習に合格して、学生証も確認済みにする"""
        self.profile.training_completed_at = timezone.now()
        self.profile.id_verified = True
        self.profile.save()

    def _accept(self, help_request):
        return self.client.post(reverse("accept_request", args=[help_request.pk]))


class RequestDetailButtonTests(SafetyTestBase):
    """依頼の詳細画面の「引き受ける」ボタン"""

    def _detail(self):
        return self.client.get(reverse("student_request_detail", args=[self.entrance.pk]))

    def test_準備ができていれば詳細画面から引き受けられる(self):
        self._make_ready()
        accept_url = reverse("accept_request", args=[self.entrance.pk])
        self.assertContains(self._detail(), f'action="{accept_url}"')
        self.assertRedirects(self._accept(self.entrance), reverse("chat", args=[self.entrance.pk]))
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.helper, self.student)

    def test_準備がまだなら押せないボタンと理由が出る(self):
        response = self._detail()
        self.assertContains(response, "この依頼を引き受ける")
        self.assertContains(response, "disabled")
        self.assertContains(response, safety.block_message("training"))
        self.assertNotContains(response, reverse("accept_request", args=[self.entrance.pk]))

    def test_講習へ移されたときは理由が出る(self):
        response = self.client.post(reverse("accept_request", args=[self.entrance.pk]), follow=True)
        self.assertContains(response, safety.block_message("training"))

    def test_時間が過ぎた依頼はその理由が出る(self):
        now = timezone.now()
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            start_at=now - timedelta(hours=2), end_at=now - timedelta(hours=1))
        response = self._detail()
        self.assertContains(response, "希望の時間が過ぎています")
        self.assertNotContains(response, "この依頼を引き受ける")


class TrainingTests(SafetyTestBase):
    """安心講習: 全問正解するまで依頼を引き受けられない"""

    def _answers(self, correct=True):
        return {f"q{i}": str(q["answer"] if correct else (q["answer"] + 1) % len(q["choices"]))
                for i, q in enumerate(safety.TRAINING_QUIZ)}

    def test_講習の前は引き受けられず講習ページへ案内される(self):
        response = self._accept(self.entrance)
        self.assertRedirects(response, reverse("student_training") + "?next="
                             + reverse("student_request_detail", args=[self.entrance.pk])
                             .replace("/", "%2F"))
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.status, HelpRequest.Status.OPEN)

    def test_講習ページに安心ルールとクイズが出る(self):
        response = self.client.get(reverse("student_training"))
        self.assertContains(response, safety.SAFETY_RULES[0][1])
        self.assertContains(response, safety.TRAINING_QUIZ[0]["question"])

    def test_まちがえると合格にならない(self):
        response = self.client.post(reverse("student_training"), self._answers(correct=False))
        self.assertContains(response, "まちがえた問題があります")
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.training_completed_at)

    def test_全問正解で合格して元の画面へ戻る(self):
        next_url = reverse("student_request_detail", args=[self.entrance.pk])
        response = self.client.post(reverse("student_training"),
                                    {**self._answers(), "next": next_url})
        self.assertRedirects(response, next_url)
        self.profile.refresh_from_db()
        self.assertIsNotNone(self.profile.training_completed_at)

    def test_外のサイトへは戻らない(self):
        response = self.client.post(reverse("student_training"),
                                    {**self._answers(), "next": "https://evil.example/"})
        self.assertRedirects(response, reverse("student_home"))

    def test_高齢者は開けない(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(reverse("student_training")), reverse("home"),
                             target_status_code=302)


class AcceptGateTests(SafetyTestBase):
    """学生証の確認・家の中の依頼の解禁・利用制限"""

    def test_学生証の確認がまだだと引き受けられない(self):
        self.profile.training_completed_at = timezone.now()
        self.profile.save()
        self.assertRedirects(self._accept(self.entrance), reverse("student_home"))
        self.entrance.refresh_from_db()
        self.assertIsNone(self.entrance.helper)

    def test_準備ができたら玄関先の依頼を引き受けられる(self):
        self._make_ready()
        self.assertRedirects(self._accept(self.entrance), reverse("chat", args=[self.entrance.pk]))
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.helper, self.student)

    def test_はじめは家の中の依頼を引き受けられない(self):
        self._make_ready()
        self._accept(self.indoor)
        self.indoor.refresh_from_db()
        self.assertEqual(self.indoor.status, HelpRequest.Status.OPEN)

    def test_活動を終えると家の中の依頼も引き受けられる(self):
        self._make_ready()
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            helper=self.student, status=HelpRequest.Status.DONE)
        self._accept(self.indoor)
        self.indoor.refresh_from_db()
        self.assertEqual(self.indoor.helper, self.student)

    def test_利用制限中の学生は引き受けられない(self):
        self._make_ready()
        self.profile.is_restricted = True
        self.profile.save()
        self._accept(self.entrance)
        self.entrance.refresh_from_db()
        self.assertIsNone(self.entrance.helper)

    def test_ホームでは引き受けられない依頼に理由が出る(self):
        self._make_ready()
        response = self.client.get(reverse("student_home"))
        self.assertContains(response, f'action="{reverse("accept_request", args=[self.entrance.pk])}"')
        self.assertNotContains(response, f'action="{reverse("accept_request", args=[self.indoor.pk])}"')
        self.assertContains(response, "家の中での依頼は")

    def test_詳細画面では講習への案内が出る(self):
        response = self.client.get(reverse("student_request_detail", args=[self.entrance.pk]))
        self.assertContains(response, "安心講習を受ける")
        self.assertNotContains(response, reverse("accept_request", args=[self.entrance.pk]))


class LocationTypeFormTests(SafetyTestBase):
    """高齢者の確認画面で、作業する場所を選べる"""

    def _save(self, **extra):
        self.client.force_login(self.senior)
        data = {
            "title": "荷物を運んでほしい", "area": "東京都北区", "address": "東京都北区赤羽台1-2-3",
            "date": (timezone.localdate() + timedelta(days=7)).isoformat(),
            "start_time": "09:00", "end_time": "12:00", "text": "荷物", "desired_time": "",
            **extra,
        }
        self.client.post(reverse("save_request"), data)
        return HelpRequest.objects.get(title="荷物を運んでほしい")

    def test_選んだ場所が保存される(self):
        self.assertEqual(self._save(location_type="outdoor").location_type, "outdoor")

    def test_選ばなかったときは家の中になる(self):
        self.assertEqual(self._save().location_type, HelpRequest.LocationType.INDOOR)


class CheckInOutTests(SafetyTestBase):
    """安全チェック: 到着と終了を記録する"""

    def setUp(self):
        super().setUp()
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            helper=self.student, status=HelpRequest.Status.ACCEPTED)
        self.active_url = reverse("student_session_active", args=[self.entrance.pk])

    def test_活動中の画面に安心ルールと到着ボタンが出る(self):
        response = self.client.get(self.active_url)
        self.assertContains(response, "安心ルール")
        self.assertContains(response, safety.SAFETY_RULES[1][1])
        self.assertContains(response, f'action="{reverse("check_in", args=[self.entrance.pk])}"')

    def test_到着と終了を記録できる(self):
        HelpRequest.objects.filter(pk=self.entrance.pk).update(start_at=timezone.now())
        self.assertRedirects(self.client.post(reverse("check_in", args=[self.entrance.pk])),
                             self.active_url)
        response = self.client.post(reverse("check_out", args=[self.entrance.pk]))
        self.assertRedirects(response, reverse("student_review", args=[self.entrance.pk]))
        self.entrance.refresh_from_db()
        self.assertIsNotNone(self.entrance.checked_in_at)
        self.assertIsNotNone(self.entrance.checked_out_at)

    def test_到着の前に終了はできない(self):
        self.client.post(reverse("check_out", args=[self.entrance.pk]))
        self.entrance.refresh_from_db()
        self.assertIsNone(self.entrance.checked_out_at)

    def test_他の人の依頼には記録できない(self):
        other = User.objects.create_user(username="other", password="pass")
        StudentProfile.objects.create(user=other, name="鈴木", university="他大学")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("check_in", args=[self.entrance.pk])).status_code, 404)

    def test_キャンセルすると到着の記録も消える(self):
        self.client.post(reverse("check_in", args=[self.entrance.pk]))
        self.client.post(reverse("student_release_request", args=[self.entrance.pk]))
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.status, HelpRequest.Status.OPEN)
        self.assertIsNone(self.entrance.checked_in_at)  # 次の学生に引き継がない

    def test_終わりの時間を過ぎても終了がなければ要確認になる(self):
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            checked_in_at=timezone.now() - timedelta(hours=3),
            end_at=timezone.now() - timedelta(minutes=1))
        self.entrance.refresh_from_db()
        self.assertTrue(self.entrance.needs_safety_check)


class SafetyReportTests(SafetyTestBase):
    """非公開の安心チェック（違和感レポート）"""

    def setUp(self):
        super().setUp()
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            helper=self.student, status=HelpRequest.Status.ACCEPTED,
            # 学生が到着して、開始の時刻を過ぎている（完了報告を送れる状態）
            start_at=timezone.now(), checked_in_at=timezone.now())
        self.url = reverse("student_review", args=[self.entrance.pk])

    def test_完了報告と一緒に安心チェックが保存される(self):
        self.client.post(self.url, {"learning_memo": "学びました", "level": "caution",
                                    "note": "耳が遠いので大きな声で"})
        report = SafetyReport.objects.get(help_request=self.entrance)
        self.assertEqual(report.target, self.senior)
        self.assertEqual(report.level, "caution")

    def test_安心チェックを選ばないと送れない(self):
        response = self.client.post(self.url, {"learning_memo": "学びました"})
        self.assertContains(response, "安心チェックを選んでください")
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.status, HelpRequest.Status.ACCEPTED)

    def test_配慮が必要を選んだら内容を書く(self):
        response = self.client.post(self.url, {"learning_memo": "学びました", "level": "unsafe"})
        self.assertContains(response, "どんなことがあったか")
        self.assertFalse(SafetyReport.objects.exists())

    def test_報告の中身は高齢者の画面に出ない(self):
        self.client.post(self.url, {"learning_memo": "学びました", "level": "caution",
                                    "note": "ひみつのメモ"})
        self.client.force_login(self.senior)
        for name in ["elderly_home", "my_requests", "elderly_history"]:
            self.assertNotContains(self.client.get(reverse(name)), "ひみつのメモ")
        self.assertNotContains(self.client.get(reverse("elderly_review", args=[self.entrance.pk])),
                               "ひみつのメモ")

    def test_次の学生には報告があったことだけ伝わる(self):
        self.client.post(self.url, {"learning_memo": "学びました", "level": "caution",
                                    "note": "ひみつのメモ"})
        response = self.client.get(reverse("student_request_detail", args=[self.indoor.pk]))
        self.assertContains(response, "配慮が必要")
        self.assertNotContains(response, "ひみつのメモ")

    def test_違う学生から報告が重なると自動で制限され一覧から消える(self):
        self.client.post(self.url, {"learning_memo": "学びました", "level": "caution", "note": "a"})
        self.senior_profile.refresh_from_db()
        self.assertFalse(self.senior_profile.is_restricted)  # 1人だけではまだ制限しない

        other = User.objects.create_user(username="other", password="pass")
        StudentProfile.objects.create(user=other, name="鈴木", university="他大学")
        safety.save_report(self.indoor, other, self.senior, SafetyReport.Level.UNSAFE, "b")
        self.senior_profile.refresh_from_db()
        self.assertTrue(self.senior_profile.is_restricted)

        later = self._request("草むしり", HelpRequest.LocationType.OUTDOOR,
                              timezone.now() + timedelta(hours=1))
        self.assertNotContains(self.client.get(reverse("student_home")), later.title)

    def test_安全だったという報告では制限しない(self):
        for i in range(3):
            user = User.objects.create_user(username=f"s{i}", password="pass")
            safety.save_report(self.entrance, user, self.senior, SafetyReport.Level.SAFE)
        self.senior_profile.refresh_from_db()
        self.assertFalse(self.senior_profile.is_restricted)


class FamilyReportTests(SafetyTestBase):
    """依頼が終わったら、ご家族へメールで知らせる"""

    def setUp(self):
        super().setUp()
        HelpRequest.objects.filter(pk=self.entrance.pk).update(
            helper=self.student, status=HelpRequest.Status.ACCEPTED,
            # 学生が到着して、開始の時刻を過ぎている（完了報告を送れる状態）
            start_at=timezone.now(), checked_in_at=timezone.now())
        self.url = reverse("student_review", args=[self.entrance.pk])

    def _report(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {"learning_memo": "学びました", "level": "safe"})

    def test_家族のメールアドレスがあれば完了を知らせる(self):
        self.senior_profile.family_email = "family@example.com"
        self.senior_profile.save()
        self._report()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["family@example.com"])
        self.assertIn("東洋大学 3年の山田太郎さん", mail.outbox[0].body)
        self.assertIn("荷物の受け取り", mail.outbox[0].body)

    def test_家族のメールアドレスがなければ送らない(self):
        self._report()
        self.assertEqual(len(mail.outbox), 0)

    def test_マイページで家族のメールアドレスを登録できる(self):
        self.client.force_login(self.senior)
        self.client.post(reverse("senior_mypage"), {
            "name": "佐藤花子", "area": "東京都北区", "family_email": "family@example.com"})
        self.senior_profile.refresh_from_db()
        self.assertEqual(self.senior_profile.family_email, "family@example.com")


class StudentIdCardTests(SafetyTestBase):
    """学生証の登録と、運営だけが見られること"""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def _upload(self, name="card.jpg", content=b"image"):
        return self.client.post(reverse("student_mypage"), {
            "upload_id_card": "1",
            "student_id_card": SimpleUploadedFile(name, content, content_type="image/jpeg"),
        })

    def test_学生証を登録すると確認待ちになる(self):
        self.profile.id_verified = True
        self.profile.save()
        self.assertRedirects(self._upload(), reverse("student_mypage"))
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.student_id_card)
        self.assertFalse(self.profile.id_verified)  # 新しい学生証は確認し直す

    def test_画像とPDF以外は登録できない(self):
        response = self._upload(name="card.exe")
        self.assertContains(response, "写真（JPG・PNG・HEIC）か PDF を選んでください")
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.student_id_card)

    def test_運営だけが学生証を見られる(self):
        self._upload()
        url = reverse("student_id_card", args=[self.profile.pk])
        self.assertEqual(self.client.get(url).status_code, 302)  # 本人でもスタッフでなければ見られない
        admin_user = User.objects.create_superuser(username="admin", password="pass")
        self.client.force_login(admin_user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"image")

    def _login_staff(self):
        self.client.force_login(User.objects.create_user(
            username="staff", password="pass", is_staff=True))

    def _review(self, **data):
        data.setdefault("card", self.profile.student_id_card.name)
        data.setdefault("name", self.profile.name)
        data.setdefault("university", self.profile.university)
        return self.client.post(reverse("review_student_id", args=[self.profile.pk]), data, follow=True)

    def test_運営でなければ確認ページを使えない(self):
        self._upload()
        self.profile.refresh_from_db()
        self.assertEqual(self.client.get(reverse("staff_student_ids")).status_code, 302)
        self._review(action="approve")
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.id_verified)

    def test_運営が承認すると確認済みになる(self):
        self._upload()
        self.profile.refresh_from_db()
        self._login_staff()
        self.assertRedirects(self.client.get(reverse("home")), reverse("staff_student_ids"))
        self.assertContains(self.client.get(reverse("staff_student_ids")), "山田太郎")
        self.assertContains(self._review(action="approve"), "確認待ちの学生証はありません")
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.id_verified)

    def test_差し戻すと理由が学生に表示され再提出できる(self):
        self._upload()
        self.profile.refresh_from_db()
        self._login_staff()
        reason = StudentIdRejectForm.REASONS[0]
        self.assertContains(self._review(action="reject", reason=reason), "確認待ちの学生証はありません")
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("student_mypage")), reason)
        self.assertContains(self.client.get(reverse("student_home")), "学生証をもう一度送ってください")
        self._upload(name="new.jpg")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.id_reject_reason, "")
        self.assertFalse(self.profile.id_verified)

    def test_理由を選ばないと差し戻せない(self):
        self._upload()
        self.profile.refresh_from_db()
        self._login_staff()
        self.assertContains(self._review(action="reject", reason=""), "差し戻す理由を選んでください")
        self.assertContains(self.client.get(reverse("staff_student_ids")), "山田太郎")

    def test_見ていない学生証は承認されない(self):
        self._upload()
        self.profile.refresh_from_db()
        old_card = self.profile.student_id_card.name
        self._upload(name="new.jpg")
        self._login_staff()
        self.assertContains(self._review(action="approve", card=old_card), "差し替えられたか")
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.id_verified)

    def test_確認中の学生には登録ではなく確認待ちと伝える(self):
        self._upload()
        self.profile.refresh_from_db()
        self.profile.training_completed_at = timezone.now()
        self.profile.save()
        self.assertEqual(safety.accept_block_reason(self.profile, self.entrance), "id_waiting")
        self.profile.id_reject_reason = "読めませんでした。"
        self.assertEqual(safety.accept_block_reason(self.profile, self.entrance), "id")

    def test_学生証のファイルがなくてもエラーにならない(self):
        StudentProfile.objects.filter(pk=self.profile.pk).update(student_id_card="student_ids/none.jpg")
        self._login_staff()
        url = reverse("student_id_card", args=[self.profile.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
