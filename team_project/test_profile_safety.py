"""マイページの保存と、学生証の確認・利用制限などの安全のしくみのテスト（B-03・B-25）

学生証には、中身が文字だけのダミーのファイルを使う。
"""
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from . import safety
from .forms import SeniorProfileForm, StudentIdCardForm, StudentIdRejectForm, StudentProfileForm
from .models import HelpRequest, SeniorProfile, StudentProfile
from .test_safety import SafetyTestBase, User

OLD_CARD = "student_ids/old.jpg"


class ProfileTestBase(SafetyTestBase):
    """講習に合格し、学生証（OLD_CARD）も承認された学生を用意する"""

    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.staff = User.objects.create_superuser(username="staff", password="pass")
        self.url = reverse("student_mypage")
        self._set(training_completed_at=timezone.now(), id_verified=True, student_id_card=OLD_CARD)

    def _set(self, **fields):
        StudentProfile.objects.filter(pk=self.profile.pk).update(**fields)
        self.profile.refresh_from_db()

    def _save(self, **data):
        """学生がマイページを保存する"""
        self.client.force_login(self.student)
        return self.client.post(self.url, {
            "name": "山田太郎", "university": "東洋大学 3年", "introduction": "", "skills": "", **data}, follow=True)

    def _save_senior(self, **data):
        self.client.force_login(self.senior)
        return self.client.post(reverse("senior_mypage"), {
            "name": "佐藤花子", "area": "東京都北区", "introduction": "", "needs": "", "family_email": "", **data})

    def _upload(self, name="new.jpg"):
        self.client.force_login(self.student)
        return self.client.post(self.url, {
            "upload_id_card": "1", "student_id_card": SimpleUploadedFile(name, b"dummy")}, follow=True)

    def _review(self, shown, **data):
        """運営が、shown（画面を開いたときのプロフィール）を見て承認・差し戻しを押す"""
        self.client.force_login(self.staff)
        return self.client.post(reverse("review_student_id", args=[shown.pk]), {
            "action": "approve", "card": shown.student_id_card.name, "name": shown.name,
            "university": shown.university, **data}, follow=True)

    def _shown(self):
        return StudentProfile.objects.get(pk=self.profile.pk)

    def _during(self, form_class, action):
        """プロフィールを読み込んでから保存するまでのあいだに、ほかの人の操作（action）が終わった状態を作る"""
        clean = form_class.clean

        def interrupted(form):
            action()
            return clean(form)
        return mock.patch.object(form_class, "clean", interrupted)

    def assertState(self, **expected):
        row = StudentProfile.objects.filter(pk=self.profile.pk).values(*expected).get()
        self.assertEqual(row, expected)

    def assertCanAccept(self, can):
        self.client.force_login(self.student)
        self._accept(self.entrance)
        self.entrance.refresh_from_db()
        self.assertEqual(self.entrance.helper, self.student if can else None)


class IdRecheckTests(ProfileTestBase):
    """B-03: 承認されたあとに名前・大学を変えると、学生証の確認がやり直しになる"""

    def test_名前か大学を変えると承認が解除され引き受けられない(self):
        for label, data in [("名前", {"name": "山田花子"}), ("大学", {"university": "別の大学 3年"}),
                            ("両方", {"name": "山田花子", "university": "別の大学 3年"})]:
            with self.subTest(label):
                self._set(name="山田太郎", university="東洋大学 3年", id_verified=True, id_reject_reason="")
                training = self.profile.training_completed_at
                response = self._save(introduction="新しい自己紹介", **data)
                self.assertContains(response, "学生証をもう一度送ってください。運営の確認が終わるまで")
                self.assertContains(response, "⚠️ もう一度送ってください")
                self.assertNotContains(response, "✅ 確認済み")
                self.assertState(id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON,
                                 introduction="新しい自己紹介", training_completed_at=training,
                                 is_restricted=False, student_id_card=OLD_CARD, **data)
                self.assertCanAccept(False)

    def test_名前と大学が同じなら承認はそのまま(self):
        for label, data in [("変更なし", {}), ("前後の空白だけ", {"name": " 山田太郎　", "university": "東洋大学 3年 "}),
                            ("ほかの項目", {"introduction": "よろしく", "skills": "スマホ"})]:
            with self.subTest(label):
                self.assertNotContains(self._save(**data), "やり直しになりました")
                self.assertState(id_verified=True, id_reject_reason="", name="山田太郎")
        self.assertCanAccept(True)

    def test_元の名前に戻しても承認は戻らない(self):
        self._save(name="山田花子")
        self._save()
        self.assertState(name="山田太郎", id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON)

    def test_再提出して承認されると引き受けられる(self):
        self._save(name="山田花子")
        self.assertContains(self._upload(), "運営が確認中です")
        self.assertCanAccept(False)
        self.client.force_login(self.staff)
        page = self.client.get(reverse("staff_student_ids"))
        # 画面のフォームに入っている値をそのまま送って承認できる
        self.assertContains(page, '<input type="hidden" name="name" value="山田花子">', count=2, html=True)
        self.assertContains(page, '<input type="hidden" name="university" value="東洋大学 3年">', count=2, html=True)
        self._review(self._shown())
        self.assertState(id_verified=True, id_reject_reason="")
        self.assertCanAccept(True)

    def test_変更前の学生証では承認できない(self):
        self._save(name="山田花子")
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("staff_student_ids")), "確認待ちの学生証はありません")
        self.assertContains(self._review(self._shown()), "名前・大学が変わったか")
        self.assertState(id_verified=False)

    def test_運営が開いていた画面の名前や大学が変わると承認も差し戻しもできない(self):
        for data in ({"name": "山田花子"}, {"university": "別の大学 3年"}):
            for action in ({}, {"action": "reject", "reason": StudentIdRejectForm.REASONS[0]}):
                with self.subTest(data=data, action=action):
                    self._set(name="山田太郎", university="東洋大学 3年", id_verified=False, id_reject_reason="")
                    shown = self._shown()
                    self._save(**data)
                    self.assertContains(self._review(shown, **action), "名前・大学が変わったか")
                    self.assertState(id_verified=False, id_reject_reason="")

    def test_名前や大学を送らない直接の承認はできない(self):
        self._set(id_verified=False)
        self.client.force_login(self.staff)
        self.client.post(reverse("review_student_id", args=[self.profile.pk]),
                         {"action": "approve", "card": OLD_CARD})
        self.assertState(id_verified=False)

    def test_保存の途中で承認されても新しい名前は承認済みにならない(self):
        self._set(id_verified=False)
        with self._during(StudentProfileForm, lambda: self._set_quietly(id_verified=True)):
            self._save(name="山田花子")
        self.assertState(name="山田花子", id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON)

    def _set_quietly(self, **fields):
        StudentProfile.objects.filter(pk=self.profile.pk).update(**fields)

    def test_引き受けた依頼とチャットと違和感レポートはそのまま使える(self):
        self.assertCanAccept(True)
        self._save(name="山田花子")
        self.entrance.refresh_from_db()
        self.assertEqual((self.entrance.status, self.entrance.helper),
                         (HelpRequest.Status.ACCEPTED, self.student))
        for name in ("student_session_active", "chat", "safety_report", "student_release_request"):
            with self.subTest(name):
                self.assertEqual(self.client.get(reverse(name, args=[self.entrance.pk])).status_code, 200)

    def test_引き受けの条件はプロフィールをロックしてから確かめる(self):
        self.client.force_login(self.student)
        with CaptureQueriesContext(connection) as queries:
            self._accept(self.entrance)
        sql = [q["sql"] for q in queries]

        def first(*words):
            return next(i for i, s in enumerate(sql) if all(w in s for w in words))
        begin = first("SAVEPOINT")
        lock = first('UPDATE "team_project_studentprofile"')
        check = next(i for i, s in enumerate(sql)
                     if i > lock and s.startswith("SELECT") and '"team_project_studentprofile"."id_verified"' in s)
        accept = first('UPDATE "team_project_helprequest"')
        release = first("RELEASE SAVEPOINT")
        self.assertEqual([begin, lock, check, accept, release], sorted([begin, lock, check, accept, release]))

    def test_画面に保存前の案内と正しい状態が出る(self):
        self.client.force_login(self.student)
        self.assertContains(self.client.get(self.url), "変えて保存すると、確認がやり直しになります")
        certificate = reverse("student_gakuchika")
        self.assertContains(self.client.get(certificate), "学生証を運営が確認済み")
        # 入力エラーで保存されなかった名前を、確認済みのように見せない
        self.assertContains(self._save(name="別の名前", university=""), '<p class="profile-name">山田太郎 さん</p>')
        self._save(name="山田花子")
        self.assertContains(self.client.get(certificate), "未確認")
        self._upload()
        self.assertContains(self.client.get(certificate), "確認中")


class AdminIdTests(ProfileTestBase):
    """B-03: 管理サイトからも、確認していない名前・学生証を承認済みにできない"""

    def _change(self, shown, **data):
        """管理サイトの編集画面（shown を表示していた）を保存する"""
        self.client.force_login(self.staff)
        fields = {"user": shown.user_id, "name": shown.name, "university": shown.university,
                  "introduction": shown.introduction, "skills": shown.skills,
                  "training_completed_at_0": f"{timezone.localtime(shown.training_completed_at):%Y-%m-%d}",
                  "training_completed_at_1": f"{timezone.localtime(shown.training_completed_at):%H:%M:%S}"}
        fields.update({f: "on" for f in ("id_verified", "is_restricted") if getattr(shown, f)})
        fields.update(data)
        return self.client.post(
            reverse("admin:team_project_studentprofile_change", args=[shown.pk]),
            {k: v for k, v in fields.items() if v is not None})

    def test_一覧からまとめて承認できず確認の画面へ移る(self):
        self._save(name="山田花子")
        self.client.force_login(self.staff)
        for action in ("open_id_review", "verify_id"):
            response = self.client.post(reverse("admin:team_project_studentprofile_changelist"),
                                        {"action": action, "_selected_action": self.profile.pk})
            self.assertState(id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON)
            if action == "open_id_review":
                self.assertRedirects(response, reverse("staff_student_ids"))

    def test_古い編集画面を保存しても承認は戻らない(self):
        shown = self._shown()
        self._save(name="山田花子")
        self.assertContains(self._change(shown, skills="追記"), "承認は「学生証の確認」の画面で行ってください")
        self.assertState(name="山田花子", id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON)

    def test_新しい名前で承認されたあとに古い編集画面を保存すると確認をやり直す(self):
        shown = self._shown()
        self._save(name="山田花子")
        self._upload()
        self._review(self._shown())
        self.assertEqual(self._change(shown).status_code, 302)
        self.assertState(name="山田太郎", id_verified=False, id_reject_reason=safety.ID_RECHECK_REASON)

    def test_名前以外の編集と承認の取り消しと制限は今までどおりできる(self):
        self.assertEqual(self._change(self._shown(), skills="追記").status_code, 302)
        self.assertState(skills="追記", id_verified=True, is_restricted=False)
        self.assertEqual(self._change(self._shown(), is_restricted="on").status_code, 302)
        self.assertState(id_verified=True, is_restricted=True)
        self.assertEqual(self._change(self._shown(), id_verified=None).status_code, 302)
        self.assertState(id_verified=False, id_reject_reason="", is_restricted=True)

    def test_管理サイトで新しく登録できる(self):
        user = User.objects.create_user(username="new", password="pass")
        self.client.force_login(self.staff)
        response = self.client.post(reverse("admin:team_project_studentprofile_add"), {
            "user": user.pk, "name": "新しい学生", "university": "大学"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(StudentProfile.objects.get(user=user).id_verified)


class ProfileSaveScopeTests(ProfileTestBase):
    """B-25: マイページの保存で、安全のしくみの状態を上書きしない"""

    def _state(self, **fields):
        return lambda: StudentProfile.objects.filter(pk=self.profile.pk).update(**fields)

    def test_学生の保存中に変わった状態が残る(self):
        now = timezone.now()
        cases = [
            ("制限", {"is_restricted": False}, {"is_restricted": True}),
            ("制限の解除", {"is_restricted": True}, {"is_restricted": False}),
            ("承認", {"id_verified": False}, {"id_verified": True}),
            ("差し戻し", {"id_verified": False}, {"id_reject_reason": "読めませんでした。"}),
            ("講習の合格", {"training_completed_at": None}, {"training_completed_at": now}),
            ("学生証の再提出", {}, {"student_id_card": "student_ids/new.jpg", "id_verified": False}),
        ]
        for label, before, after in cases:
            with self.subTest(label):
                self._set(**{"is_restricted": False, "id_verified": True, "id_reject_reason": "",
                             "training_completed_at": now, "student_id_card": OLD_CARD, **before})
                with self._during(StudentProfileForm, self._state(**after)):
                    self._save(skills=label)
                self.assertState(skills=label, **after)

    def test_高齢者の保存中に変わった制限が残る(self):
        for restricted in (True, False):
            with self.subTest(restricted=restricted):
                rows = SeniorProfile.objects.filter(user=self.senior)
                rows.update(is_restricted=not restricted)
                with self._during(SeniorProfileForm, lambda: rows.update(is_restricted=restricted)):
                    self._save_senior(needs="電球の交換", family_email="family@example.com")
                self.assertEqual(rows.values_list("is_restricted", "needs", "family_email").get(),
                                 (restricted, "電球の交換", "family@example.com"))

    def test_学生証の提出中に変わった状態が残る(self):
        with self._during(StudentIdCardForm, self._state(is_restricted=True, name="山田花子", skills="スマホ")):
            self._upload()
        self.assertState(is_restricted=True, name="山田花子", skills="スマホ", id_verified=False)
        self.assertNotEqual(self._shown().student_id_card.name, OLD_CARD)

    def test_編集できない項目を直接送っても変わらない(self):
        self._set(is_restricted=True, id_verified=False, id_reject_reason="読めませんでした。",
                  training_completed_at=None)
        forged = {"is_restricted": "", "id_verified": "on", "id_reject_reason": "", "user": self.senior.pk,
                  "training_completed_at": "2026-01-01 00:00", "student_id_card": "student_ids/x.jpg"}
        self._save(skills="スマホ", **forged)
        self.assertState(skills="スマホ", is_restricted=True, id_verified=False, user=self.student.pk,
                         id_reject_reason="読めませんでした。", training_completed_at=None,
                         student_id_card=OLD_CARD)
        SeniorProfile.objects.update(is_restricted=True)
        self._save_senior(needs="買い物", is_restricted="", user=self.student.pk)
        senior = SeniorProfile.objects.get(user=self.senior)
        self.assertEqual((senior.is_restricted, senior.needs), (True, "買い物"))

    def test_制限中に名前を変えても制限は残る(self):
        self._set(is_restricted=True)
        self._save(name="山田花子")
        self.assertState(name="山田花子", is_restricted=True, id_verified=False)

    def test_保存の前にプロフィールをロックする(self):
        self.client.force_login(self.student)
        with CaptureQueriesContext(connection) as queries:
            self._save(name="山田花子")
        table = '"team_project_studentprofile"'
        sql = [q["sql"] for q in queries if table in q["sql"]]
        updates = [i for i, s in enumerate(sql) if s.startswith("UPDATE")]
        self.assertEqual(len(updates), 2)
        lock, save = updates
        self.assertEqual(sql[lock].count(" = "), 2)  # 値を変えない更新（SET が1つ、WHERE が1つ）
        self.assertTrue(any(s.startswith("SELECT") for s in sql[lock + 1:save]))  # ロックしてから読む
        for column in ("is_restricted", "training_completed_at", "student_id_card"):
            self.assertNotIn(f'"{column}" =', sql[save])

    def test_保存の途中でアカウントが消えてもエラーにならない(self):
        with self._during(SeniorProfileForm, lambda: SeniorProfile.objects.filter(user=self.senior).delete()):
            self.assertEqual(self._save_senior().status_code, 302)
        self.assertFalse(SeniorProfile.objects.filter(user=self.senior).exists())
