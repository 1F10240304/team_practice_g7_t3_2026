from datetime import date, datetime, time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Cancellation, ChatMessage, HelpRequest, Review, SeniorProfile, StudentProfile, TalkTheme
from .views import _schedule_from_text

User = get_user_model()

# このファイルのテストは、安心・安全のしくみ（講習・学生証・家の中の依頼の解禁）より前からあるもの。
# 学生は「準備が終わった学生」として作り、家の中の依頼もはじめから引き受けられるようにする。
# 安心・安全のしくみ自体のテストは test_safety.py にある。
_safety_override = override_settings(SAFETY_INDOOR_UNLOCK_DONE_COUNT=0)


def setUpModule():
    _safety_override.enable()


def tearDownModule():
    _safety_override.disable()


def make_student(**kwargs):
    """安心講習に合格して、学生証も確認済みの学生のプロフィールを作る"""
    kwargs.setdefault("training_completed_at", timezone.now())
    kwargs.setdefault("id_verified", True)
    return StudentProfile.objects.create(**kwargs)


class StudentMypageTests(TestCase):
    """学生マイページ"""

    def setUp(self):
        self.user = User.objects.create_user(username="student", password="pass")
        make_student(user=self.user, name="山田太郎", university="東洋大学 3年")
        self.url = reverse("student_mypage")
        self.data = {
            "name": "山田太郎",
            "university": "東洋大学 3年",
            "introduction": "よろしくお願いします",
            "skills": "スマホの使い方を教えられます",
        }

    def test_ログインしていないとログイン画面へ移動する(self):
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")

    def test_自分のプロフィールが表示される(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "山田太郎")

    def test_保存するとプロフィールが上書きされる(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {**self.data, "name": "山田花子"})
        self.assertRedirects(response, self.url)
        self.assertEqual(StudentProfile.objects.filter(user=self.user).count(), 1)
        self.assertEqual(StudentProfile.objects.get(user=self.user).name, "山田花子")

    def test_必須項目が空だと保存されない(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {**self.data, "name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(StudentProfile.objects.get(user=self.user).name, "山田太郎")

    def test_他のユーザーのプロフィールは表示されない(self):
        other = User.objects.create_user(username="other", password="pass")
        make_student(user=other, name="別の学生", university="他大学")
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertNotContains(response, "別の学生")

    def test_高齢者マイページを開くと自分のマイページに戻される(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("senior_mypage"), {"name": "x", "area": "y"}, follow=True)
        self.assertRedirects(response, self.url)
        self.assertFalse(SeniorProfile.objects.filter(user=self.user).exists())


class SeniorMypageTests(TestCase):
    """高齢者マイページ"""

    def setUp(self):
        self.user = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.user, name="佐藤一郎", area="東京都北区")
        self.url = reverse("senior_mypage")
        self.data = {
            "name": "佐藤一郎",
            "area": "東京都北区",
            "introduction": "",
            "needs": "電球の交換",
        }

    def test_ログインしていないとログイン画面へ移動する(self):
        response = self.client.get(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")

    def test_自分のプロフィールが表示される(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "佐藤一郎")

    def test_保存するとプロフィールが上書きされる(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, self.url)
        self.assertEqual(SeniorProfile.objects.get(user=self.user).needs, "電球の交換")

    def test_必須項目が空だと保存されない(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, {**self.data, "area": ""})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SeniorProfile.objects.get(user=self.user).area, "東京都北区")

    def test_学生マイページを開くと自分のマイページに戻される(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("student_mypage"), follow=True)
        self.assertRedirects(response, self.url)
        self.assertFalse(StudentProfile.objects.filter(user=self.user).exists())


class MypageRedirectTests(TestCase):
    """/mypage/ の振り分け"""

    def test_学生は学生マイページへ(self):
        user = User.objects.create_user(username="student", password="pass")
        make_student(user=user, name="山田", university="東洋大学")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse("mypage")), reverse("student_mypage"))

    def test_高齢者は高齢者マイページへ(self):
        user = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=user, name="佐藤", area="北区")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse("mypage")), reverse("senior_mypage"))

    def test_役割がないユーザーは登録画面へ(self):
        user = User.objects.create_user(username="admin", password="pass")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse("mypage")), reverse("select_role"))
        response = self.client.get(reverse("student_mypage"), follow=True)
        self.assertRedirects(response, reverse("select_role"))


class SignupTests(TestCase):
    """新規登録"""

    def test_役割の選択画面が開ける(self):
        response = self.client.get(reverse("select_role"))
        self.assertContains(response, reverse("student_signup"))
        self.assertContains(response, reverse("senior_signup"))

    def test_学生として登録するとログインして学生ホームへ(self):
        response = self.client.post(reverse("student_signup"), {
            "username": "taro",
            "password1": "Tsukuba-2026-pass",
            "password2": "Tsukuba-2026-pass",
            "name": "山田太郎",
            "university": "東洋大学 3年",
        }, follow=True)
        self.assertRedirects(response, reverse("student_home"))
        self.assertEqual(StudentProfile.objects.get(user__username="taro").name, "山田太郎")
        self.assertTrue(response.context["user"].is_authenticated)

    def test_高齢者として登録するとログインして高齢者ホームへ(self):
        response = self.client.post(reverse("senior_signup"), {
            "username": "ichiro",
            "password1": "Tsukuba-2026-pass",
            "password2": "Tsukuba-2026-pass",
            "name": "佐藤一郎",
            "area": "東京都北区",
        }, follow=True)
        self.assertRedirects(response, reverse("elderly_home"))
        self.assertEqual(SeniorProfile.objects.get(user__username="ichiro").area, "東京都北区")

    def test_パスワードが一致しないと何も作られない(self):
        response = self.client.post(reverse("student_signup"), {
            "username": "taro",
            "password1": "Tsukuba-2026-pass",
            "password2": "different-pass-99",
            "name": "山田太郎",
            "university": "東洋大学 3年",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="taro").exists())

    def test_プロフィールが空だと何も作られない(self):
        response = self.client.post(reverse("senior_signup"), {
            "username": "ichiro",
            "password1": "Tsukuba-2026-pass",
            "password2": "Tsukuba-2026-pass",
            "name": "",
            "area": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="ichiro").exists())

    def test_ログイン済みで登録画面を開くとマイページへ(self):
        user = User.objects.create_user(username="taro", password="pass")
        make_student(user=user, name="山田", university="東洋大学")
        self.client.force_login(user)
        for name in ["select_role", "student_signup", "senior_signup"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("mypage"),
                                 target_status_code=302)


class HomeTests(TestCase):
    """ホームの振り分けと、ホーム⇔マイページの移動"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="北区")

    def test_学生は学生ホームへ(self):
        self.client.force_login(self.student)
        self.assertRedirects(self.client.get(reverse("home")), reverse("student_home"))

    def test_高齢者は高齢者ホームへ(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(reverse("home")), reverse("elderly_home"))

    def test_役割がないユーザーは登録画面へ(self):
        user = User.objects.create_user(username="admin", password="pass")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse("home")), reverse("select_role"))

    def test_ログインしていないと学生ホームは開けない(self):
        url = reverse("student_home")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_高齢者が学生ホームを開くと自分のホームに戻される(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("student_home"), follow=True)
        self.assertRedirects(response, reverse("elderly_home"))

    def test_学生ホームとマイページを行き来できる(self):
        self.client.force_login(self.student)
        home = self.client.get(reverse("student_home"))
        self.assertContains(home, "山田太郎さん")
        self.assertContains(home, f'href="{reverse("student_mypage")}"')
        self.assertContains(self.client.get(reverse("student_mypage")),
                            f'href="{reverse("student_home")}"')

    def test_高齢者ホームとマイページを行き来できる(self):
        self.client.force_login(self.senior)
        self.assertContains(self.client.get(reverse("elderly_home")),
                            f'href="{reverse("senior_mypage")}"')
        self.assertContains(self.client.get(reverse("senior_mypage")),
                            f'href="{reverse("elderly_home")}"')

    def test_高齢者のマイページから一覧へ行ける(self):
        self.client.force_login(self.senior)
        self.assertContains(self.client.get(reverse("senior_mypage")),
                            f'href="{reverse("my_requests")}"')


class StudentHomeRequestTests(TestCase):
    """学生ホームの依頼一覧"""

    def setUp(self):
        user = User.objects.create_user(username="student", password="pass")
        make_student(user=user, name="山田", university="東洋大学")
        self.client.force_login(user)
        start = timezone.now()
        end = start + timedelta(hours=1)
        self.setagaya = HelpRequest.objects.create(
            title="電球の交換", area="東京都世田谷区", start_at=start, end_at=end)
        HelpRequest.objects.create(
            title="買い物の付き添い", area="東京都北区", start_at=start, end_at=end)
        HelpRequest.objects.create(
            title="引き受け済みの依頼", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.ACCEPTED)

    def test_募集中の依頼だけが表示される(self):
        response = self.client.get(reverse("student_home"))
        self.assertContains(response, "電球の交換")
        self.assertContains(response, "買い物の付き添い")
        self.assertNotContains(response, "引き受け済みの依頼")

    def test_地域で絞り込める(self):
        response = self.client.get(reverse("student_home"), {"area": "世田谷"})
        self.assertContains(response, "電球の交換")
        self.assertNotContains(response, "買い物の付き添い")

    def test_ログインしていないと依頼一覧を開けない(self):
        self.client.logout()
        url = reverse("request_list")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

    def test_一覧から依頼の詳細へ行ける(self):
        detail_url = reverse("student_request_detail", args=[self.setagaya.pk])
        self.assertContains(self.client.get(reverse("student_home")), f'href="{detail_url}"')
        self.assertContains(self.client.get(detail_url), "電球の交換")

    def test_詳細からホームに戻れる(self):
        response = self.client.get(reverse("student_request_detail", args=[self.setagaya.pk]))
        self.assertContains(response, "ホームに戻る")
        self.assertContains(response, f'href="{reverse("student_home")}"')
        self.assertNotContains(response, f'href="{reverse("request_list")}"')

    def test_前の依頼一覧のURLはホームへ移る(self):
        self.assertRedirects(self.client.get(reverse("request_list")), reverse("student_home"))

    def test_引き受けるとチャット画面に移動する(self):
        response = self.client.post(reverse("accept_request", args=[self.setagaya.pk]))
        self.assertRedirects(response, reverse("chat", args=[self.setagaya.pk]))
        self.setagaya.refresh_from_db()
        self.assertEqual(self.setagaya.status, HelpRequest.Status.ACCEPTED)


class LoginLogoutTests(TestCase):
    """ログイン・ログアウト"""

    def setUp(self):
        self.user = User.objects.create_user(username="taro", password="pass")
        make_student(user=self.user, name="山田", university="東洋大学")

    def test_ログイン画面から登録画面へ行ける(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, reverse("select_role"))

    def test_学生がログインすると学生ホームへ(self):
        response = self.client.post(reverse("login"), {"username": "taro", "password": "pass"},
                                    follow=True)
        self.assertRedirects(response, reverse("student_home"))

    def test_高齢者がログインすると高齢者ホームへ(self):
        senior = User.objects.create_user(username="ichiro", password="pass")
        SeniorProfile.objects.create(user=senior, name="佐藤", area="北区")
        response = self.client.post(reverse("login"), {"username": "ichiro", "password": "pass"},
                                    follow=True)
        self.assertRedirects(response, reverse("elderly_home"))

    def test_パスワードが違うとログインできない(self):
        response = self.client.post(reverse("login"), {"username": "taro", "password": "wrong"})
        self.assertContains(response, "ユーザー名またはパスワードが違います")

    def test_ログアウトするとログイン画面へ(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertRedirects(self.client.get(reverse("student_mypage")),
                             f"{reverse('login')}?next={reverse('student_mypage')}")


class ProfileAdminTests(TestCase):
    """管理画面にプロフィールが出ること"""

    def setUp(self):
        admin_user = User.objects.create_superuser(username="admin", password="pass")
        self.client.force_login(admin_user)

    def test_学生プロフィールの一覧が開ける(self):
        response = self.client.get(reverse("admin:team_project_studentprofile_changelist"))
        self.assertEqual(response.status_code, 200)

    def test_高齢者プロフィールの一覧が開ける(self):
        response = self.client.get(reverse("admin:team_project_seniorprofile_changelist"))
        self.assertEqual(response.status_code, 200)


class HelpRequestAdminTests(TestCase):
    """管理画面で依頼を見られること"""

    def setUp(self):
        admin_user = User.objects.create_superuser(username="admin", password="pass")
        self.client.force_login(admin_user)
        start = timezone.now()
        end = start + timedelta(hours=1)
        HelpRequest.objects.create(
            title="電球の交換", area="東京都世田谷区", start_at=start, end_at=end)
        HelpRequest.objects.create(
            title="買い物の付き添い", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.ACCEPTED)
        self.url = reverse("admin:team_project_helprequest_changelist")

    def test_依頼の一覧が開ける(self):
        response = self.client.get(self.url)
        self.assertContains(response, "電球の交換")
        self.assertContains(response, "買い物の付き添い")

    def test_状態で絞り込める(self):
        response = self.client.get(self.url, {"status__exact": "accepted"})
        self.assertContains(response, "買い物の付き添い")
        self.assertNotContains(response, "電球の交換")

    def test_地域で検索できる(self):
        response = self.client.get(self.url, {"q": "世田谷"})
        self.assertContains(response, "電球の交換")
        self.assertNotContains(response, "買い物の付き添い")


class AcceptRequestTests(TestCase):
    """依頼の引き受け"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田", university="東洋大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤", area="北区")
        start = timezone.now()
        self.help_request = HelpRequest.objects.create(
            title="電球の交換", area="東京都世田谷区",
            start_at=start, end_at=start + timedelta(hours=1))
        self.url = reverse("accept_request", args=[self.help_request.pk])

    def test_ログインしていないと引き受けられない(self):
        response = self.client.post(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.OPEN)

    def test_高齢者は引き受けられない(self):
        self.client.force_login(self.senior)
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("home"), target_status_code=302)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.OPEN)

    def test_GETでは引き受けられない(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.OPEN)

    def test_引き受け済みの依頼をもう一度引き受けても変わらない(self):
        self.help_request.status = HelpRequest.Status.ACCEPTED
        self.help_request.save()
        self.client.force_login(self.student)
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("student_home"))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_完了した依頼は募集中に戻らない(self):
        self.help_request.status = HelpRequest.Status.DONE
        self.help_request.save()
        self.client.force_login(self.student)
        self.client.post(self.url)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)

    def test_存在しない依頼は404(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("accept_request", args=[9999]))
        self.assertEqual(response.status_code, 404)


class HelpRequestHelperTests(TestCase):
    """依頼を引き受けた学生（helper）"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        start = timezone.now()
        self.help_request = HelpRequest.objects.create(
            title="電球の交換", area="東京都世田谷区",
            start_at=start, end_at=start + timedelta(hours=1))

    def test_作ったばかりの依頼は引き受けた学生が空(self):
        self.assertIsNone(self.help_request.helper)

    def test_引き受けた学生を記録して学生側からたどれる(self):
        self.help_request.helper = self.student
        self.help_request.save()
        self.assertEqual(list(self.student.helped_requests.all()), [self.help_request])

    def test_学生のアカウントが消えても依頼は残る(self):
        self.help_request.helper = self.student
        self.help_request.save()
        self.student.delete()
        self.help_request.refresh_from_db()
        self.assertIsNone(self.help_request.helper)


class StudentAcceptedRequestsTests(TestCase):
    """引き受けた学生の記録と、引き受けた依頼の一覧"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤", area="北区")
        start = timezone.now()
        end = start + timedelta(hours=1)
        self.open_request = HelpRequest.objects.create(
            title="電球の交換", area="東京都世田谷区", start_at=start, end_at=end)
        self.mine = HelpRequest.objects.create(
            title="買い物の付き添い", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.mine_done = HelpRequest.objects.create(
            title="庭の草むしり", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.DONE, helper=self.student)
        HelpRequest.objects.create(
            title="他の学生の依頼", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.ACCEPTED, helper=self.other)
        self.url = reverse("student_home") + "?tab=accepted"

    def test_引き受けると自分がhelperとして記録される(self):
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[self.open_request.pk]))
        self.open_request.refresh_from_db()
        self.assertEqual(self.open_request.helper, self.student)

    def test_引き受け済みの依頼のhelperは書き換わらない(self):
        self.client.force_login(self.other)
        self.client.post(reverse("accept_request", args=[self.mine.pk]))
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.helper, self.student)

    def test_自分が引き受けた依頼だけが表示される(self):
        self.client.force_login(self.student)
        response = self.client.get(self.url)
        self.assertContains(response, "買い物の付き添い")
        self.assertContains(response, "庭の草むしり")
        self.assertNotContains(response, "他の学生の依頼")
        self.assertNotContains(response, "電球の交換")

    def test_引き受け済みと完了に分かれる(self):
        self.client.force_login(self.student)
        response = self.client.get(self.url)
        self.assertEqual(list(response.context["accepted_requests"]), [self.mine])
        self.assertEqual(list(response.context["done_requests"]), [self.mine_done])

    def test_引き受けた依頼が一覧に出る(self):
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[self.open_request.pk]))
        self.assertContains(self.client.get(self.url), "電球の交換")

    def test_ログインしていないと開けない(self):
        self.assertRedirects(self.client.get(self.url), f"{reverse('login')}?next={self.url}")

    def test_前のURLは引き受けた依頼タブへ移る(self):
        self.client.force_login(self.student)
        self.assertRedirects(self.client.get(reverse("student_accepted_requests")), self.url)

    def test_タブを指定しないと受付中の依頼が出る(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_home"))
        self.assertEqual(response.context["tab"], "open")
        self.assertContains(response, "電球の交換")
        self.assertNotContains(response, "買い物の付き添い")

    def test_引き受けた依頼タブには受付中の依頼が出ない(self):
        self.client.force_login(self.student)
        response = self.client.get(self.url)
        self.assertEqual(response.context["tab"], "accepted")
        self.assertNotContains(response, "電球の交換")

    def test_知らないタブは受付中の依頼になる(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_home"), {"tab": "xxx"})
        self.assertEqual(response.context["tab"], "open")

    def test_タブにこれからの依頼の件数が出る(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_home"))
        self.assertEqual(response.context["accepted_count"], 1)
        self.assertContains(response, f'href="{self.url}"')

    def test_高齢者が開くと自分のホームに戻される(self):
        self.client.force_login(self.senior)
        response = self.client.get(self.url, follow=True)
        self.assertRedirects(response, reverse("elderly_home"))


class CompleteRequestTests(TestCase):
    """依頼の完了とトークテーマ"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        start = timezone.now()
        end = start + timedelta(hours=1)
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", start_at=start, end_at=end,
            status=HelpRequest.Status.ACCEPTED, helper=self.student,
            checked_in_at=start)  # 完了にできるのは、開始の時刻を過ぎて到着の記録があるときだけ
        self.open_request = HelpRequest.objects.create(
            title="買い物をお願いしたいです", area="東京都北区", start_at=start, end_at=end)
        self.url = reverse("complete_request", args=[self.help_request.pk])

    def test_完了にすると状態が完了になり一覧に戻る(self):
        self.client.force_login(self.student)
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("student_home") + "?tab=accepted")
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)

    def test_完了にするとトークテーマが作られ一覧に表示される(self):
        self.client.force_login(self.student)
        self.client.post(self.url)
        theme = TalkTheme.objects.get(help_request=self.help_request)
        self.assertIn("明かり", theme.text)
        self.assertContains(self.client.get(reverse("student_home") + "?tab=accepted"), theme.text)

    def test_AIの関数があればその文章を使う(self):
        self.client.force_login(self.student)
        with mock.patch("team_project.ai.generate_talk_theme", create=True,
                        return_value="好きな季節の話"):
            self.client.post(self.url)
        self.assertEqual(self.help_request.talk_theme.text, "好きな季節の話")

    def test_AIが失敗しても完了になる(self):
        self.client.force_login(self.student)
        with mock.patch("team_project.ai.generate_talk_theme", create=True,
                        side_effect=RuntimeError("通信エラー")):
            self.client.post(self.url)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        self.assertTrue(self.help_request.talk_theme.text)

    def test_他の学生が引き受けた依頼は完了にできない(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_募集中の依頼は完了にできない(self):
        self.client.force_login(self.student)
        url = reverse("complete_request", args=[self.open_request.pk])
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_完了した依頼をもう一度完了にしてもトークテーマは1つだけ(self):
        self.client.force_login(self.student)
        self.client.post(self.url)
        self.assertRedirects(self.client.post(self.url), reverse("student_home") + "?tab=accepted")
        self.assertEqual(TalkTheme.objects.filter(help_request=self.help_request).count(), 1)

    def test_ログインしていないと完了にできない(self):
        response = self.client.post(self.url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}")

    def test_GETでは完了にできない(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 405)


class StudentRequestDetailTests(TestCase):
    """学生の依頼詳細: 開いた依頼の内容が出て、その依頼を引き受ける"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=senior, name="佐藤花子", area="東京都北区")
        start = timezone.now() + timedelta(days=1)
        self.first = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=senior,
            start_at=start, end_at=start + timedelta(hours=2))
        self.second = HelpRequest.objects.create(
            title="買い物をお願いしたいです", area="東京都板橋区", requester=senior,
            start_at=start, end_at=start + timedelta(hours=2))
        self.client.force_login(self.student)

    def test_開いた依頼の内容が表示される(self):
        response = self.client.get(reverse("student_request_detail", args=[self.second.pk]))
        self.assertContains(response, "買い物をお願いしたいです")
        self.assertContains(response, "東京都板橋区")
        self.assertContains(response, "佐藤花子")
        self.assertNotContains(response, "電球の交換")

    def test_引き受けボタンは開いた依頼のIDに送られる(self):
        response = self.client.get(reverse("student_request_detail", args=[self.second.pk]))
        self.assertContains(response, f'action="{reverse("accept_request", args=[self.second.pk])}"')

    def test_引き受け済みの依頼は詳細を開けず一覧に戻る(self):
        HelpRequest.objects.filter(pk=self.second.pk).update(status=HelpRequest.Status.ACCEPTED)
        response = self.client.get(reverse("student_request_detail", args=[self.second.pk]), follow=True)
        self.assertRedirects(response, reverse("student_home"))
        self.assertContains(response, "すでに引き受けられているか、募集が終わっています")
        self.assertNotContains(response, "佐藤花子")   # 依頼した方の名前は見せない

    def test_ない依頼は404(self):
        self.assertEqual(self.client.get(reverse("student_request_detail", args=[9999])).status_code, 404)

    def test_ログインしていないとログイン画面へ(self):
        self.client.logout()
        response = self.client.get(reverse("student_request_detail", args=[self.first.pk]))
        self.assertEqual(response.status_code, 302)


@mock.patch("team_project.ai._call_ai_mop", return_value=None)  # テストではAIに通信しない
class ElderlyRequestFlowTests(TestCase):
    """高齢者の依頼の流れ: ホーム → 依頼作成（マイク） → 確認 → 待機"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.save_data = {
            "title": "電球の交換をお願いしたいです", "area": "東京都北区",
            "address": "東京都北区赤羽台1-2-3 ひまわり荘101",
            # 日にちは固定せず「1週間後」にする（過ぎた日時は保存できないため）
            "date": (timezone.localdate() + timedelta(days=7)).isoformat(),
            "start_time": "09:00", "end_time": "12:00",
            "text": "明日の午前中に電球を替えてほしい", "desired_time": "明日 午前中",
        }

    def test_ホームから依頼作成へ行ける(self, _):
        self.client.force_login(self.senior)
        self.assertContains(self.client.get(reverse("elderly_home")),
                            f'href="{reverse("create_request")}"')
        response = self.client.get(reverse("create_request"))
        self.assertContains(response, f'action="{reverse("confirm_request")}"')

    def test_話した内容から確認画面が作られる(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"),
                                    {"text": "明日の午前中に電球を替えてほしい"})
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, 'value="東京都北区"')  # 場所はプロフィールの地域
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.assertContains(response, f'value="{tomorrow.isoformat()}"')
        self.assertContains(response, 'value="09:00"')
        self.assertContains(response, f'action="{reverse("save_request")}"')

    def test_聞き取れなかった項目が確認画面に出る(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"), {"text": "買い物に行ってほしい"})
        self.assertContains(response, "場所、日時が分かりませんでした")

    def test_全部聞き取れたときは注意を出さない(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"),
                                    {"text": "明日の午前中に世田谷区で電球を替えてほしい"})
        self.assertNotContains(response, "分かりませんでした")

    def test_何も話していないと依頼作成に戻る(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"), {"text": "  "})
        self.assertContains(response, "お願いしたいことを話すか、書いてください。")
        self.assertTemplateUsed(response, "elderly_request_create.html")

    def test_これでお願いすると保存されて受付完了画面へ(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("save_request"), self.save_data)
        help_request = HelpRequest.objects.get()
        self.assertRedirects(response, reverse("request_received", args=[help_request.pk]))
        self.assertContains(self.client.get(response.url), "お願いを受け付けました")
        self.assertEqual(help_request.requester, self.senior)
        self.assertEqual(help_request.status, HelpRequest.Status.OPEN)
        self.assertEqual(timezone.localtime(help_request.start_at).hour, 9)
        self.assertContains(self.client.get(reverse("elderly_status"), follow=True), "学生を探しています")

    def test_ホームに待っているお願いの状況が出る(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        response = self.client.get(reverse("elderly_home"))
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, "学生を探しています")
        self.assertContains(response, 'id="live-update"')
        HelpRequest.objects.update(status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.assertContains(self.client.get(reverse("elderly_home")), "山田太郎 さんが来てくれます")

    def test_ほかの人の受付完了画面は開けない(self, _):
        other = User.objects.create_user(username="other_senior", password="pass")
        SeniorProfile.objects.create(user=other, name="鈴木花子", area="東京都北区")
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        self.client.force_login(other)
        pk = HelpRequest.objects.get().pk
        self.assertEqual(self.client.get(reverse("request_received", args=[pk])).status_code, 404)

    def test_終わりの時間が始まりより前だと保存しない(self, _):
        self.client.force_login(self.senior)
        data = {**self.save_data, "start_time": "12:00", "end_time": "09:00"}
        response = self.client.post(reverse("save_request"), data)
        self.assertContains(response, "終わりの時間は、始まりの時間より後にしてください。")
        self.assertFalse(HelpRequest.objects.exists())

    def test_保存した依頼は学生ホームに出る(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("student_home")),
                            "電球の交換をお願いしたいです")

    def test_学生が引き受けると待機画面に学生の名前が出る(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        HelpRequest.objects.update(status=HelpRequest.Status.ACCEPTED, helper=self.student)
        response = self.client.get(reverse("elderly_status"), follow=True)
        self.assertContains(response, "山田太郎 さん")
        self.assertContains(response, "東洋大学")

    # ---- 住所
    def test_住所が保存される(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        self.assertEqual(HelpRequest.objects.get().address, "東京都北区赤羽台1-2-3 ひまわり荘101")

    def test_住所がないと保存しない(self, _):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("save_request"), {**self.save_data, "address": " "})
        self.assertContains(response, "住所を入れてください。")
        self.assertFalse(HelpRequest.objects.exists())

    def test_確認画面に前回の住所が入っている(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        response = self.client.post(reverse("confirm_request"), {"text": "買い物に行ってほしい"})
        self.assertContains(response, 'value="東京都北区赤羽台1-2-3 ひまわり荘101"')

    def test_住所は募集中の一覧と詳細には出ない(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        help_request = HelpRequest.objects.get()
        self.client.force_login(self.student)
        for url in [reverse("student_home"),
                    reverse("student_request_detail", args=[help_request.pk])]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "電球の交換をお願いしたいです")
                self.assertNotContains(response, "赤羽台1-2-3")

    def test_引き受けると住所が見える(self, _):
        self.client.force_login(self.senior)
        self.client.post(reverse("save_request"), self.save_data)
        help_request = HelpRequest.objects.get()
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[help_request.pk]))
        self.assertContains(self.client.get(reverse("student_home") + "?tab=accepted"),
                            "東京都北区赤羽台1-2-3 ひまわり荘101")
        response = self.client.get(reverse("student_session_active", args=[help_request.pk]))
        self.assertContains(response, "東京都北区赤羽台1-2-3 ひまわり荘101")
        self.assertContains(response, "地図で見る")

    def test_待っている依頼がなければ待機画面からホームへ(self, _):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(reverse("elderly_status")),
                             reverse("elderly_home"))

    def test_学生は依頼を作れない(self, _):
        self.client.force_login(self.student)
        response = self.client.post(reverse("save_request"), self.save_data, follow=True)
        self.assertRedirects(response, reverse("student_home"))
        self.assertFalse(HelpRequest.objects.exists())

    def test_ログインしていないと依頼作成は開けない(self, _):
        url = reverse("create_request")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")


class ScheduleFromTextTests(TestCase):
    """AIがまとめた希望日時 → 確認画面の日にちと時間の初期値"""
    today = date(2026, 10, 21)

    def test_明日の午前中(self):
        self.assertEqual(_schedule_from_text("明日 午前中", self.today),
                         (date(2026, 10, 22), time(9), time(12)))

    def test_月日と時刻(self):
        self.assertEqual(_schedule_from_text("11/3（火）14時", self.today),
                         (date(2026, 11, 3), time(14), time(16)))

    def test_過ぎた日付は来年(self):
        self.assertEqual(_schedule_from_text("1月5日 午後", self.today),
                         (date(2027, 1, 5), time(13), time(17)))

    def test_午後や分のついた時刻を読み取る(self):
        for text, start, end in [
            ("明日 午後3時", time(15), time(17)), ("明日 夜7時", time(19), time(21)),
            ("明日 午前3時", time(3), time(5)), ("明日 3時", time(15), time(17)),
            ("明日 14:30", time(14, 30), time(16, 30)), ("明日 午後3時半", time(15, 30), time(17, 30)),
            ("明日 午後12時", time(12), time(14)), ("明日 2時間くらい", time(10), time(12)),
        ]:
            with self.subTest(text=text):
                self.assertEqual(_schedule_from_text(text, self.today)[1:], (start, end))

    def test_読み取れないときは明日の10時から12時(self):
        self.assertEqual(_schedule_from_text("", self.today),
                         (date(2026, 10, 22), time(10), time(12)))


class StudentReportTests(TestCase):
    """学生の完了報告: 学びメモを保存して、依頼を完了にする"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now()
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2),
            status=HelpRequest.Status.ACCEPTED, helper=self.student,
            checked_in_at=start)  # 完了にできるのは、開始の時刻を過ぎて到着の記録があるときだけ
        self.url = reverse("student_review", args=[self.help_request.pk])
        self.client.force_login(self.student)

    def test_送信先はプロフィール更新ではなくこの依頼の報告(self):
        response = self.client.get(self.url)
        self.assertContains(response, f'action="{self.url}"')
        self.assertNotContains(response, f'action="{reverse("student_mypage")}"')

    def test_送ると学びメモが保存されて依頼が完了になる(self):
        response = self.client.post(self.url, {"level": "safe", "learning_memo": "昔の商店街の話を聞きました"})
        self.assertRedirects(response, reverse("student_home"))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.learning_memo, "昔の商店街の話を聞きました")
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        self.assertTrue(TalkTheme.objects.filter(help_request=self.help_request).exists())

    def test_プロフィールは書き換わらない(self):
        self.client.post(self.url, {"level": "safe", "learning_memo": "学びました"})
        self.assertEqual(StudentProfile.objects.get(user=self.student).name, "山田太郎")

    def test_学びメモは書かなくても送れる(self):
        response = self.client.post(self.url, {"level": "safe", "learning_memo": "  "})
        self.assertRedirects(response, reverse("student_home"))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        self.assertEqual(self.help_request.learning_memo.strip(), "")

    def test_安心チェックを選ばないと送れない(self):
        response = self.client.post(self.url, {"learning_memo": "学びました"})
        self.assertContains(response, "安心チェックを選んでください")
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_安心チェックに英語の空の選択肢が出ない(self):
        response = self.client.get(self.url)
        self.assertNotContains(response, "Select an option")
        self.assertNotContains(response, "---------")
        self.assertEqual(len(list(response.context["safety_form"]["level"])), 3)

    def test_完了後も学びメモを書き直せる(self):
        self.client.post(self.url, {"level": "safe", "learning_memo": "最初のメモ"})
        self.client.post(self.url, {"level": "safe", "learning_memo": "書き直したメモ"})
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.learning_memo, "書き直したメモ")
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        self.assertContains(self.client.get(self.url), "書き直したメモ")

    def test_他の学生の依頼は報告できない(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"level": "safe", "learning_memo": "x"}).status_code, 404)

    def test_引き受けていない依頼は報告できない(self):
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            status=HelpRequest.Status.OPEN, helper=None)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_高齢者は開けない(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(self.url), reverse("home"), target_status_code=302)

    def test_ログインしていないとログイン画面へ(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_活動中の画面からこの依頼の完了報告へ行ける(self):
        response = self.client.get(reverse("student_session_active", args=[self.help_request.pk]))
        self.assertContains(response, f'href="{self.url}"')


class StudentFlowTests(TestCase):
    """学生の流れ: 引き受けた依頼 → 活動中 → 完了報告 → 活動証明書"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now()
        end = start + timedelta(hours=2)
        self.active = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=end, status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.done = HelpRequest.objects.create(
            title="買い物をお願いしたいです", area="東京都板橋区", requester=self.senior,
            start_at=start, end_at=end, status=HelpRequest.Status.DONE, helper=self.student,
            learning_memo="お出汁のとり方を教わりました")
        self.done_no_memo = HelpRequest.objects.create(
            title="庭の草むしりをお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=end, status=HelpRequest.Status.DONE, helper=self.student)
        Review.objects.create(help_request=self.done, reviewer=self.senior, rating=5)
        Review.objects.create(help_request=self.done_no_memo, reviewer=self.senior, rating=4)
        # 学生が高齢者を評価しても、「もらったありがとう」には数えない
        Review.objects.create(help_request=self.done, reviewer=self.student, rating=1)
        self.client.force_login(self.student)

    def test_活動中の画面に引き受けた依頼の内容が出る(self):
        response = self.client.get(reverse("student_session_active", args=[self.active.pk]))
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, "佐藤花子")
        self.assertContains(response, "東京都北区")
        self.assertNotContains(response, "世田谷区のおばあちゃん")

    def test_活動中の画面は自分が引き受けた依頼だけ(self):
        self.client.force_login(self.other)
        url = reverse("student_session_active", args=[self.active.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_完了した依頼の活動中の画面は一覧に戻される(self):
        response = self.client.get(reverse("student_session_active", args=[self.done.pk]))
        self.assertRedirects(response, reverse("student_home") + "?tab=accepted")

    def test_引き受けた依頼の一覧から活動中と完了報告へ行ける(self):
        response = self.client.get(reverse("student_home") + "?tab=accepted")
        self.assertContains(response, f'href="{reverse("student_session_active", args=[self.active.pk])}"')
        self.assertContains(response, f'href="{reverse("student_review", args=[self.done.pk])}"')
        self.assertContains(response, "学びメモを書き直す")
        self.assertContains(response, "学びを記録する")

    def test_ホームとマイページから行ける(self):
        self.assertContains(self.client.get(reverse("student_home")),
                            f'href="{reverse("student_home")}?tab=accepted"')
        self.assertContains(self.client.get(reverse("student_mypage")),
                            f'href="{reverse("student_gakuchika")}"')

    def test_ガクチカに実際の記録が出る(self):
        response = self.client.get(reverse("student_gakuchika"))
        self.assertContains(response, "買い物をお願いしたいです")
        self.assertContains(response, "お出汁のとり方を教わりました")
        self.assertContains(response, "★★★★★")
        self.assertNotContains(response, "昔の商店街は夕方")
        self.assertNotContains(response, "電球の交換")  # まだ完了していない依頼は出ない

    def test_ガクチカの回数と星の数(self):
        response = self.client.get(reverse("student_gakuchika"))
        self.assertEqual(response.context["done_count"], 2)
        self.assertEqual(response.context["total_stars"], 9)  # 5 + 4（学生が書いた1は数えない）
        self.assertEqual(response.context["average_rating"], 4.5)

    def test_メモがない完了済みの依頼から学びの記録へ行ける(self):
        response = self.client.get(reverse("student_gakuchika"))
        self.assertContains(response, f'href="{reverse("student_review", args=[self.done_no_memo.pk])}"')

    def test_他の学生の記録は出ない(self):
        self.client.force_login(self.other)
        response = self.client.get(reverse("student_gakuchika"))
        self.assertEqual(response.context["done_count"], 0)
        self.assertContains(response, "まだ完了した活動がありません")
        self.assertNotContains(response, "買い物をお願いしたいです")


class StudentReleaseRequestTests(TestCase):
    """学生の引き受けのキャンセル: 依頼は募集中に戻る"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now() + timedelta(days=1)
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2),
            status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.url = reverse("student_release_request", args=[self.help_request.pk])
        self.client.force_login(self.student)

    def test_確認画面が出てまだキャンセルされない(self):
        response = self.client.get(self.url)
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, "募集中に戻り")
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_キャンセルすると依頼は募集中に戻る(self):
        response = self.client.post(self.url)
        self.assertRedirects(response, reverse("student_home"))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.OPEN)
        self.assertIsNone(self.help_request.helper)
        self.assertEqual(self.help_request.requester, self.senior)

    def test_キャンセルした依頼は他の学生が引き受けられる(self):
        self.client.post(self.url)
        self.assertContains(self.client.get(reverse("student_home")), "電球の交換をお願いしたいです")
        self.client.force_login(self.other)
        self.client.post(reverse("accept_request", args=[self.help_request.pk]))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.helper, self.other)

    def test_キャンセルするとチャットの履歴が消える(self):
        ChatMessage.objects.create(help_request=self.help_request, sender=self.student, text="こんにちは")
        ChatMessage.objects.create(help_request=self.help_request, sender=self.senior, text="お願いします")
        self.client.post(self.url)
        self.assertFalse(ChatMessage.objects.filter(help_request=self.help_request).exists())

    def test_キャンセルしたことが画面に出る(self):
        response = self.client.post(self.url, follow=True)
        self.assertContains(response, "引き受けをキャンセルしました")

    def test_他の学生はキャンセルできない(self):
        self.client.force_login(self.other)
        self.client.post(self.url)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)
        self.assertEqual(self.help_request.helper, self.student)

    def test_完了した依頼はキャンセルできない(self):
        HelpRequest.objects.filter(pk=self.help_request.pk).update(status=HelpRequest.Status.DONE)
        self.client.post(self.url)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        self.assertEqual(self.help_request.helper, self.student)

    def test_2回押しても壊れない(self):
        self.client.post(self.url)
        response = self.client.post(self.url, follow=True)
        self.assertContains(response, "すでにキャンセル済み")
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.OPEN)

    def test_高齢者は開けない(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.post(self.url), reverse("home"), target_status_code=302)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_ログインしていないとログイン画面へ(self):
        self.client.logout()
        self.assertEqual(self.client.post(self.url).status_code, 302)
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_活動中の画面と引き受けた依頼の一覧からキャンセルへ行ける(self):
        active = self.client.get(reverse("student_session_active", args=[self.help_request.pk]))
        self.assertContains(active, f'href="{self.url}"')
        accepted = self.client.get(reverse("student_home"), {"tab": "accepted"})
        self.assertContains(accepted, f'href="{self.url}"')

    def test_キャンセルすると高齢者に知らせる(self):
        self.client.post(self.url)
        self.help_request.refresh_from_db()
        self.assertIsNotNone(self.help_request.helper_released_at)
        self.client.force_login(self.senior)
        notice = "引き受けた学生がキャンセルしました"
        self.assertContains(self.client.get(reverse("elderly_home")), notice)
        self.assertContains(self.client.get(reverse("my_requests")), notice)
        self.assertContains(
            self.client.get(reverse("elderly_request_status", args=[self.help_request.pk])), notice)

    def test_キャンセルしていない依頼には知らせが出ない(self):
        self.client.force_login(self.senior)
        self.assertNotContains(self.client.get(reverse("elderly_home")), "キャンセルしました")
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            status=HelpRequest.Status.OPEN, helper=None)
        self.assertNotContains(self.client.get(reverse("elderly_home")), "キャンセルしました")

    def test_ほかの学生が引き受けると知らせは消える(self):
        self.client.post(self.url, follow=True)  # 学生が自分のホームでお知らせを見る
        self.client.force_login(self.other)
        self.client.post(reverse("accept_request", args=[self.help_request.pk]))
        self.help_request.refresh_from_db()
        self.assertIsNone(self.help_request.helper_released_at)
        self.client.force_login(self.senior)
        self.assertNotContains(self.client.get(reverse("elderly_home")), "キャンセルしました")
        self.assertContains(self.client.get(reverse("elderly_home")), "来てくれます")

    def test_キャンセルで高齢者の画面が自動更新される(self):
        self.client.force_login(self.senior)
        before = self.client.get(reverse("live_version", args=["senior"])).json()
        self.client.force_login(self.student)
        self.client.post(self.url)
        self.client.force_login(self.senior)
        after = self.client.get(reverse("live_version", args=["senior"])).json()
        self.assertNotEqual(before, after)


class StudentThanksTests(TestCase):
    """学生から高齢者への評価（ありがとう）"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now()
        end = start + timedelta(hours=2)
        self.done = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=end, status=HelpRequest.Status.DONE, helper=self.student)
        self.active = HelpRequest.objects.create(
            title="買い物をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=end, status=HelpRequest.Status.ACCEPTED, helper=self.student)
        self.url = reverse("student_thanks", args=[self.done.pk])
        self.client.force_login(self.student)

    def test_評価の画面が出る(self):
        response = self.client.get(self.url)
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, "佐藤花子")
        self.assertContains(response, f'action="{self.url}"')

    def test_星を選んで送ると保存される(self):
        response = self.client.post(self.url, {"rating": "4", "comment": "ありがとうございました"})
        self.assertRedirects(response, self.url)
        review = Review.objects.get(help_request=self.done, reviewer=self.student)
        self.assertEqual(review.rating, 4)
        self.assertEqual(review.comment, "ありがとうございました")
        self.assertContains(self.client.get(self.url), "送信しました")

    def test_ひとことは書かなくてもよい(self):
        self.client.post(self.url, {"rating": "5"})
        self.assertEqual(Review.objects.get(reviewer=self.student).comment, "")

    def test_星を選ばないと送れない(self):
        response = self.client.post(self.url, {"comment": "x"})
        self.assertContains(response, "星をタップして評価を選んでください")
        self.assertFalse(Review.objects.exists())

    def test_星は1から5だけ(self):
        for value in ("0", "6"):
            self.client.post(self.url, {"rating": value})
        self.assertFalse(Review.objects.exists())

    def test_2回目は保存されない(self):
        self.client.post(self.url, {"rating": "5"})
        self.client.post(self.url, {"rating": "1"})
        self.assertEqual(Review.objects.filter(reviewer=self.student).count(), 1)
        self.assertEqual(Review.objects.get(reviewer=self.student).rating, 5)

    def test_完了していない依頼は評価できない(self):
        url = reverse("student_thanks", args=[self.active.pk])
        self.assertRedirects(self.client.get(url), reverse("student_home") + "?tab=accepted")
        self.assertEqual(self.client.post(url, {"rating": "5"}).status_code, 302)
        self.assertFalse(Review.objects.exists())

    def test_他の学生の依頼は評価できない(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url, {"rating": "5"}).status_code, 404)
        self.assertFalse(Review.objects.exists())

    def test_高齢者は開けない(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(self.url), reverse("home"), target_status_code=302)

    def test_ログインしていないとログイン画面へ(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_引き受けた依頼の一覧から評価へ行ける(self):
        response = self.client.get(reverse("student_home"), {"tab": "accepted"})
        self.assertContains(response, f'href="{self.url}"')
        self.assertContains(response, "高齢者に評価を送る")

    def test_送ったあとは一覧に送信済みと出る(self):
        self.client.post(self.url, {"rating": "5"})
        response = self.client.get(reverse("student_home"), {"tab": "accepted"})
        self.assertContains(response, "評価を送りました")
        self.assertNotContains(response, "高齢者に評価を送る")

    def test_学生の評価はガクチカのありがとうに数えない(self):
        self.client.post(self.url, {"rating": "5"})
        response = self.client.get(reverse("student_gakuchika"))
        self.assertEqual(response.context["total_stars"], 0)

    def test_高齢者の評価の画面は学生の評価の影響を受けない(self):
        self.client.post(self.url, {"rating": "5"})
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_review", args=[self.done.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["review"])


class StudentReliabilityTests(TestCase):
    """学生のキャンセル率・直前キャンセルの回数（学生本人にも高齢者にも見える）"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")

    def _request(self, hours_from_now=72, status=HelpRequest.Status.ACCEPTED, helper="student", title="電球の交換"):
        start = timezone.now() + timedelta(hours=hours_from_now)
        return HelpRequest.objects.create(
            title=title, area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2),
            status=status, helper=getattr(self, helper) if helper else None)

    def _release(self, help_request):
        self.client.force_login(self.student)
        return self.client.post(reverse("student_release_request", args=[help_request.pk]))

    def _stats(self):
        self.client.force_login(self.student)
        return self.client.get(reverse("student_mypage")).context["stats"]

    # ---- 記録される
    def test_キャンセルすると記録が残る(self):
        help_request = self._request()
        self._release(help_request)
        cancellation = Cancellation.objects.get()
        self.assertEqual(cancellation.student, self.student)
        self.assertEqual(cancellation.help_request, help_request)

    def test_開始まで24時間以内は直前キャンセル(self):
        self._release(self._request(hours_from_now=23))
        self.assertTrue(Cancellation.objects.get().is_last_minute)

    def test_開始まで24時間より前は直前キャンセルではない(self):
        self._release(self._request(hours_from_now=25))
        self.assertFalse(Cancellation.objects.get().is_last_minute)

    def test_もう始まっている依頼のキャンセルも直前キャンセル(self):
        self._release(self._request(hours_from_now=-1))
        self.assertTrue(Cancellation.objects.get().is_last_minute)

    def test_キャンセルできなかったときは記録されない(self):
        done = self._request(status=HelpRequest.Status.DONE)
        self._release(done)
        other_students = self._request(helper="other")
        self._release(other_students)
        self.assertFalse(Cancellation.objects.exists())

    def test_2回押しても1回しか記録されない(self):
        help_request = self._request()
        self._release(help_request)
        self._release(help_request)
        self.assertEqual(Cancellation.objects.count(), 1)

    def test_依頼が消えてもキャンセルの記録は残る(self):
        help_request = self._request()
        self._release(help_request)
        help_request.delete()
        self.assertEqual(Cancellation.objects.filter(student=self.student).count(), 1)

    # ---- 数え方
    def test_実績がないときは割合を出さない(self):
        stats = self._stats()
        self.assertEqual(stats["resolved_count"], 0)
        self.assertIsNone(stats["cancel_rate"])
        self.assertEqual(stats["last_minute_count"], 0)

    def test_キャンセル率は完了とキャンセルの合計で割る(self):
        for _ in range(3):
            self._request(status=HelpRequest.Status.DONE)
        self._release(self._request(hours_from_now=72))
        stats = self._stats()
        self.assertEqual(stats["done_count"], 3)
        self.assertEqual(stats["canceled_count"], 1)
        self.assertEqual(stats["cancel_rate"], 25)
        self.assertEqual(stats["last_minute_count"], 0)

    def test_引き受け中の依頼は割合に数えない(self):
        self._request(status=HelpRequest.Status.DONE)
        self._request(status=HelpRequest.Status.ACCEPTED)
        stats = self._stats()
        self.assertEqual(stats["resolved_count"], 1)
        self.assertEqual(stats["cancel_rate"], 0)

    def test_直前キャンセルの回数が増える(self):
        self._release(self._request(hours_from_now=2))
        self._release(self._request(hours_from_now=5))
        self._release(self._request(hours_from_now=100))
        stats = self._stats()
        self.assertEqual(stats["canceled_count"], 3)
        self.assertEqual(stats["last_minute_count"], 2)
        self.assertEqual(stats["cancel_rate"], 100)

    def test_キャンセルしたあとに別の依頼を完了すると率が下がる(self):
        self._release(self._request(hours_from_now=72))
        self._request(status=HelpRequest.Status.DONE)
        self.assertEqual(self._stats()["cancel_rate"], 50)

    def test_同じ依頼を引き受け直してもキャンセルの記録は消えない(self):
        help_request = self._request()
        self._release(help_request)
        self.client.post(reverse("accept_request", args=[help_request.pk]))
        self.assertEqual(Cancellation.objects.filter(student=self.student).count(), 1)

    def test_平均の星は高齢者が送った評価だけ(self):
        first = self._request(status=HelpRequest.Status.DONE, title="A")
        second = self._request(status=HelpRequest.Status.DONE, title="B")
        Review.objects.create(help_request=first, reviewer=self.senior, rating=5)
        Review.objects.create(help_request=second, reviewer=self.senior, rating=4)
        Review.objects.create(help_request=second, reviewer=self.student, rating=1)
        stats = self._stats()
        self.assertEqual(stats["avg_rating"], 4.5)
        self.assertEqual(stats["rating_count"], 2)

    def test_他の学生のキャンセルは数えない(self):
        other_request = self._request(helper="other")
        self.client.force_login(self.other)
        self.client.post(reverse("student_release_request", args=[other_request.pk]))
        stats = self._stats()
        self.assertEqual(stats["canceled_count"], 0)

    # ---- 学生に見える
    def test_学生のマイページに実績が出る(self):
        self._request(status=HelpRequest.Status.DONE)
        self._release(self._request(hours_from_now=2))
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_mypage"))
        self.assertContains(response, "あなたの信頼実績")
        self.assertContains(response, "キャンセル率")
        self.assertContains(response, "50")
        self.assertContains(response, "直前キャンセル")

    def test_ガクチカにも実績が出る(self):
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("student_gakuchika")), "信頼実績")

    def test_キャンセル確認画面に直前キャンセルの注意が出る(self):
        near = self._request(hours_from_now=3)
        far = self._request(hours_from_now=100, title="買い物")
        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(reverse("student_release_request", args=[near.pk])), "直前キャンセルとして記録")
        response = self.client.get(reverse("student_release_request", args=[far.pk]))
        self.assertNotContains(response, "直前キャンセルとして記録")
        self.assertContains(response, "キャンセル率")

    def test_確認画面を開いただけでは記録されない(self):
        near = self._request(hours_from_now=3)
        self.client.force_login(self.student)
        self.client.get(reverse("student_release_request", args=[near.pk]))
        self.assertFalse(Cancellation.objects.exists())

    # ---- 高齢者に見える
    def test_来てくれる学生の実績が高齢者のホームに出る(self):
        self._request(status=HelpRequest.Status.DONE)
        self._release(self._request(hours_from_now=2, title="前の依頼"))
        self._request(title="いまの依頼")
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_home"))
        self.assertContains(response, "山田太郎")
        self.assertContains(response, "約束の取りやめ")
        self.assertContains(response, "前日以内の取りやめ")
        self.assertNotContains(response, "キャンセル率")
        self.assertContains(response, "50")

    def test_高齢者の待機画面の学生カードに実績が出る(self):
        self._request(status=HelpRequest.Status.DONE)
        self._release(self._request(hours_from_now=2, title="前の依頼"))
        current = self._request(title="いまの依頼")
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_request_status", args=[current.pk]))
        self.assertContains(response, "約束の取りやめ")
        self.assertEqual(response.context["helper_stats"]["last_minute_count"], 1)

    def test_お願いした一覧に引き受けた学生の実績が出る(self):
        self._request(status=HelpRequest.Status.DONE)
        self._request(title="いまの依頼")
        self.client.force_login(self.senior)
        self.assertContains(self.client.get(reverse("my_requests")), "約束の取りやめ")

    def test_はじめての学生はそう表示される(self):
        self._request()
        self.client.force_login(self.senior)
        self.assertContains(self.client.get(reverse("elderly_home")), "はじめての学生さんです")

    def test_学生が決まっていない依頼には実績を出さない(self):
        self._request(status=HelpRequest.Status.OPEN, helper=None)
        self.client.force_login(self.senior)
        self.assertNotContains(self.client.get(reverse("elderly_home")), "約束の取りやめ")

    def test_高齢者の画面に出るのは引き受けた学生の分だけ(self):
        self._release(self._request(hours_from_now=2, title="前の依頼"))
        self._request(title="いまの依頼", helper="other")
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_home"))
        self.assertContains(response, "鈴木")
        self.assertNotContains(response, "約束の取りやめ <b>1</b>回（<b>100</b>%）")


class PersonaFeedbackTests(TestCase):
    """ペルソナ評価（12/16）で挙がった指摘のうち、すぐ直せたもの"""

    def setUp(self):
        self.student = User.objects.create_user(username="student", password="pass")
        StudentProfile.objects.create(user=self.student, name="山田太郎", university="東洋大学")
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        start = timezone.now() + timedelta(days=3)
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2),
            status=HelpRequest.Status.ACCEPTED, helper=self.student)

    # ---- 学生側
    def test_依頼詳細の一覧に戻るは学生ホームへ(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_request_detail", args=[self.help_request.pk]))
        self.assertContains(response, f'href="{reverse("student_home")}"')
        self.assertNotContains(response, f'href="{reverse("request_list")}"')

    def test_講習Q2の選択肢は途中で切れていない(self):
        from .safety import TRAINING_QUIZ
        for q in TRAINING_QUIZ:
            for choice in q["choices"]:
                self.assertGreaterEqual(len(choice), 6, choice)

    # ---- 体調不良などのキャンセル
    def _release(self, data=None):
        self.client.force_login(self.student)
        return self.client.post(
            reverse("student_release_request", args=[self.help_request.pk]), data or {})

    def test_やむを得ない事情のチェックが確認画面に出る(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_release_request", args=[self.help_request.pk]))
        self.assertContains(response, 'name="unavoidable"')
        self.assertContains(response, "やむを得ない事情")

    def test_やむを得ない事情のキャンセルは数えない(self):
        self._release({"unavoidable": "on"})
        cancellation = Cancellation.objects.get()
        self.assertTrue(cancellation.is_unavoidable)
        from .views import _student_stats
        stats = _student_stats(self.student)
        self.assertEqual(stats["canceled_count"], 0)
        self.assertEqual(stats["last_minute_count"], 0)
        self.assertIsNone(stats["cancel_rate"])
        self.assertEqual(stats["unavoidable_count"], 1)

    def test_直前でもやむを得ない事情なら直前キャンセルに数えない(self):
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            start_at=timezone.now() + timedelta(hours=2))
        self._release({"unavoidable": "on"})
        from .views import _student_stats
        self.assertEqual(_student_stats(self.student)["last_minute_count"], 0)

    def test_チェックしなければ今までどおり数える(self):
        self._release()
        from .views import _student_stats
        stats = _student_stats(self.student)
        self.assertEqual(stats["canceled_count"], 1)
        self.assertEqual(stats["unavoidable_count"], 0)

    def test_やむを得ない事情の回数は本人のマイページにだけ出る(self):
        self._release({"unavoidable": "on"})
        self.assertContains(self.client.get(reverse("student_mypage")), "やむを得ない事情")
        self.client.force_login(self.senior)
        self.assertNotContains(self.client.get(reverse("elderly_home")), "やむを得ない事情")

    # ---- 高齢者側
    def test_デモ用ボタンは通常は出ない(self):
        self.client.force_login(self.senior)
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            status=HelpRequest.Status.OPEN, helper=None)
        url = reverse("elderly_request_status", args=[self.help_request.pk])
        response = self.client.get(url)
        self.assertNotContains(response, "魔法のボタン")
        self.assertNotContains(response, "demo-match-btn")

    def test_デモモードのときだけデモ用ボタンが出る(self):
        from django.test import override_settings
        self.client.force_login(self.senior)
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            status=HelpRequest.Status.OPEN, helper=None)
        url = reverse("elderly_request_status", args=[self.help_request.pk])
        with override_settings(DEMO_MODE=True):
            self.assertContains(self.client.get(url), "demo-match-btn")

    def test_ホームでは手伝ってほしいが一番上のお願いより先に出る(self):
        self.client.force_login(self.senior)
        html = self.client.get(reverse("elderly_home")).content.decode()
        self.assertIn("手伝ってほしい", html)
        self.assertIn("いまのお願い", html)
        self.assertLess(html.index("手伝ってほしい</h3>"), html.index("いまのお願い"))

    def test_やさしい言葉に置きかえた(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_request_status", args=[self.help_request.pk]))
        self.assertContains(response, "学生さんが決まりました")
        self.assertContains(response, "メッセージ")
        self.assertNotContains(response, "マッチングしました")
        self.assertNotContains(response, "（チャット）")

    def test_確認画面に日時を選ぶ大きなボタンがある(self):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"), {"text": "明日の午前中に電球を替えてほしい"})
        for label in ("今日", "明日", "あさって", "午前", "午後", "夕方"):
            self.assertContains(response, f">{label}</button>")
        self.assertContains(response, 'data-days="1"')
        self.assertContains(response, 'data-start="09:00" data-end="12:00"')

    def test_確認画面の時間の欄は拡大しても折り返す(self):
        self.client.force_login(self.senior)
        response = self.client.post(reverse("confirm_request"), {"text": "明日の午前中に電球を替えてほしい"})
        self.assertContains(response, "flex flex-wrap gap-4")

    def test_引き受けた依頼の操作はボタンで次にやることが1つ目立つ(self):
        # 「完了報告をする」は、到着して開始の時刻を過ぎてから出る
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            start_at=timezone.now(), checked_in_at=timezone.now())
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_home"), {"tab": "accepted"})
        html = response.content.decode()
        self.assertEqual(html.count("card-btn-primary"), 1)
        self.assertIn("▶ 活動を始める", html)
        self.assertContains(response, 'class="card-btn card-btn-secondary"', count=2)

    def test_活動中の画面に緊急連絡先がある(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_session_active", args=[self.help_request.pk]))
        self.assertContains(response, "110番")
        self.assertContains(response, "119番")
        self.assertNotContains(response, "運営への連絡：")

    def test_運営の連絡先を設定すると活動中の画面に出る(self):
        from django.test import override_settings
        self.client.force_login(self.student)
        with override_settings(SUPPORT_CONTACT="電話 03-0000-0000"):
            response = self.client.get(
                reverse("student_session_active", args=[self.help_request.pk]))
        self.assertContains(response, "運営への連絡：電話 03-0000-0000")

    def test_学生の画面にオレンジと青が混ざらない(self):
        import pathlib
        template_dir = pathlib.Path(__file__).parent / "templates"
        for name in ("student_gakuchika", "student_release", "student_request_detail",
                     "student_review", "student_session_active", "student_thanks",
                     "student_training", "chat"):
            text = (template_dir / f"{name}.html").read_text(encoding="utf-8")
            self.assertNotIn("blue-", text, name)

    def test_薄い灰色の文字を使っていない(self):
        import pathlib
        css_dir = pathlib.Path(__file__).parent / "static" / "css"
        for path in css_dir.glob("*.css"):
            self.assertNotIn("#9ca3af", path.read_text(encoding="utf-8"), path.name)


class PageAccessTests(TestCase):
    """どの画面も、ログインしていて役割が合う人だけが開ける"""

    SENIOR_PAGES = ["elderly_home", "elderly_history"]
    STUDENT_PAGES = ["student_gakuchika"]

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")

    def _all_urls(self):
        urls = [reverse(name) for name in self.SENIOR_PAGES + self.STUDENT_PAGES]
        return urls + [reverse("student_session_active", args=[1])]

    def test_ログインしていないとログイン画面へ(self):
        for url in self._all_urls():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("login")))

    def test_高齢者は高齢者の画面を開ける(self):
        self.client.force_login(self.senior)
        for name in self.SENIOR_PAGES:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_学生は学生の画面を開ける(self):
        self.client.force_login(self.student)
        for name in self.STUDENT_PAGES:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_学生が高齢者の画面を開くと学生ホームへ(self):
        self.client.force_login(self.student)
        for name in self.SENIOR_PAGES:
            with self.subTest(name=name):
                self.assertRedirects(self.client.get(reverse(name)), reverse("home"),
                                     target_status_code=302)

    def test_高齢者が学生の画面を開くと高齢者ホームへ(self):
        self.client.force_login(self.senior)
        for name in self.STUDENT_PAGES:
            with self.subTest(name=name):
                self.assertRedirects(self.client.get(reverse(name)), reverse("home"),
                                     target_status_code=302)

    def test_依頼作成の次へボタンはフォームを送信する(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("create_request"))
        self.assertContains(response, '<button type="submit" id="submit-btn"')

    def test_記録がないときは依頼作成へ案内する(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_history"))
        self.assertContains(response, "まだ終わったお願いはありません。")
        self.assertContains(response, f'href="{reverse("create_request")}"')


class ElderlyReviewTests(TestCase):
    """高齢者が来てくれた学生を評価する（評価を送ると依頼が完了になる）"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        # 学生が到着して、開始の時刻を過ぎた依頼（それまでは「ありがとう」を送れない）
        start = timezone.now() - timedelta(hours=1)
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区",
            start_at=start, end_at=start + timedelta(hours=2),
            requester=self.senior, helper=self.student,
            status=HelpRequest.Status.ACCEPTED, checked_in_at=start)
        self.url = reverse("elderly_review", args=[self.help_request.pk])
        self.client.force_login(self.senior)

    def test_来てくれた学生の名前と依頼が表示される(self):
        response = self.client.get(self.url)
        self.assertContains(response, "山田太郎 さん")
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, f'action="{self.url}"')

    def test_評価を送ると保存されて依頼が完了になる(self):
        response = self.client.post(self.url, {"rating": "5", "comment": "助かりました"})
        self.assertRedirects(response, self.url)
        review = Review.objects.get(help_request=self.help_request)
        self.assertEqual((review.reviewer, review.rating, review.comment),
                         (self.senior, 5, "助かりました"))
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.DONE)
        # 学生が完了を押したときと同じく、トークテーマも作られる
        self.assertTrue(TalkTheme.objects.filter(help_request=self.help_request).exists())

    def test_送ったあとは送信済みの表示になる(self):
        self.client.post(self.url, {"rating": "4"})
        response = self.client.get(self.url)
        self.assertContains(response, "送信しました！")
        self.assertNotContains(response, "評価を送る")

    def test_二度送っても評価は1件だけ(self):
        self.client.post(self.url, {"rating": "5"})
        self.client.post(self.url, {"rating": "1"})
        self.assertEqual(Review.objects.get(help_request=self.help_request).rating, 5)

    def test_星を選ばないと保存されない(self):
        response = self.client.post(self.url, {"rating": "", "comment": "ありがとう"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "星をタップして評価を選んでください。")
        self.assertFalse(Review.objects.exists())
        self.help_request.refresh_from_db()
        self.assertEqual(self.help_request.status, HelpRequest.Status.ACCEPTED)

    def test_星は1から5まで(self):
        for rating in ["0", "6"]:
            with self.subTest(rating=rating):
                self.client.post(self.url, {"rating": rating})
                self.assertFalse(Review.objects.exists())

    def test_学生が先に完了にしていても評価できる(self):
        HelpRequest.objects.filter(pk=self.help_request.pk).update(status=HelpRequest.Status.DONE)
        self.client.post(self.url, {"rating": "5"})
        self.assertTrue(Review.objects.filter(help_request=self.help_request).exists())

    def test_ほかの人の依頼は評価できない(self):
        other = User.objects.create_user(username="other", password="pass")
        SeniorProfile.objects.create(user=other, name="鈴木花子", area="東京都北区")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"rating": "5"}).status_code, 404)
        self.assertFalse(Review.objects.exists())

    def test_まだ誰も引き受けていない依頼は評価できない(self):
        HelpRequest.objects.filter(pk=self.help_request.pk).update(
            helper=None, status=HelpRequest.Status.OPEN)
        self.assertRedirects(self.client.get(self.url), reverse("my_requests"))

    def test_学生は高齢者の評価画面を開けない(self):
        self.client.force_login(self.student)
        self.assertRedirects(self.client.get(self.url), reverse("home"),
                             target_status_code=302)

    def test_ログインしていないとログイン画面へ(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_待機画面の終わったらボタンから評価画面へ行ける(self):
        response = self.client.get(reverse("elderly_status"), follow=True)
        self.assertContains(response, f'href="{self.url}"')

    def test_一覧には評価していない依頼にだけありがとうボタンが出る(self):
        self.assertContains(self.client.get(reverse("my_requests")), f'href="{self.url}"')
        self.client.post(self.url, {"rating": "5"})
        self.assertNotContains(self.client.get(reverse("my_requests")), f'href="{self.url}"')



class ElderlyRequestManageTests(TestCase):
    """高齢者の依頼ごとの待機画面・取り消し・これまでの記録・もう一度頼む"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        SeniorProfile.objects.create(user=self.other, name="鈴木花子", area="東京都北区")
        self.client.force_login(self.senior)

    def _create(self, title="電球の交換をお願いしたいです", requester=None, **kwargs):
        # 日にちは固定せず「1週間後の14時」にする（日付が過ぎてもテストが壊れないように）
        self.start_day = timezone.localdate() + timedelta(days=7)
        start = timezone.make_aware(datetime.combine(self.start_day, time(14, 0)))
        return HelpRequest.objects.create(
            title=title, area="東京都北区", start_at=start, end_at=start + timedelta(hours=2),
            requester=requester or self.senior, **kwargs)

    # ---- 待機画面の振り分け
    def test_待っている依頼が1件ならその待機画面へ(self):
        r = self._create()
        self.assertRedirects(self.client.get(reverse("elderly_status")),
                             reverse("elderly_request_status", args=[r.pk]))

    def test_待っている依頼が2件以上なら一覧へ(self):
        self._create()
        self._create(title="買い物をお願いしたいです")
        self.assertRedirects(self.client.get(reverse("elderly_status")), reverse("my_requests"))

    def test_それぞれの依頼の待機画面を開ける(self):
        first = self._create()
        second = self._create(title="買い物をお願いしたいです")
        response = self.client.get(reverse("elderly_request_status", args=[first.pk]))
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertNotContains(response, "買い物をお願いしたいです")
        response = self.client.get(reverse("elderly_request_status", args=[second.pk]))
        self.assertContains(response, "買い物をお願いしたいです")

    def test_取り消した依頼と終わった依頼は待っている数に入らない(self):
        self._create(status=HelpRequest.Status.CANCELED)
        self._create(status=HelpRequest.Status.DONE, helper=self.student)
        self.assertRedirects(self.client.get(reverse("elderly_status")), reverse("elderly_home"))

    def test_終わった依頼の待機画面は一覧へ(self):
        r = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        self.assertRedirects(self.client.get(reverse("elderly_request_status", args=[r.pk])),
                             reverse("my_requests"))

    def test_ほかの人の依頼の待機画面は開けない(self):
        r = self._create(requester=self.other)
        self.assertEqual(
            self.client.get(reverse("elderly_request_status", args=[r.pk])).status_code, 404)

    # ---- 取り消し
    def test_募集中の待機画面に取り消しボタンが出る(self):
        r = self._create()
        response = self.client.get(reverse("elderly_request_status", args=[r.pk]))
        self.assertContains(response, f'action="{reverse("cancel_request", args=[r.pk])}"')

    def test_学生が到着するまでは取り消しへ進める(self):
        r = self._create(status=HelpRequest.Status.ACCEPTED, helper=self.student)
        url = reverse("elderly_request_status", args=[r.pk])
        self.assertContains(self.client.get(url), reverse("cancel_request", args=[r.pk]))
        HelpRequest.objects.filter(pk=r.pk).update(checked_in_at=timezone.now())
        self.assertNotContains(self.client.get(url), reverse("cancel_request", args=[r.pk]))

    def test_募集中なら取り消せて学生の一覧から消える(self):
        r = self._create()
        response = self.client.post(reverse("cancel_request", args=[r.pk]), follow=True)
        self.assertRedirects(response, reverse("my_requests"))
        self.assertContains(response, "お願いを取り消しました。")
        self.assertContains(response, "✖ 取り消しました")
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.CANCELED)
        self.client.force_login(self.student)
        self.assertNotContains(self.client.get(reverse("student_home")),
                               "電球の交換をお願いしたいです")

    def test_取り消した依頼は引き受けられない(self):
        r = self._create(status=HelpRequest.Status.CANCELED)
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[r.pk]))
        r.refresh_from_db()
        self.assertEqual((r.status, r.helper), (HelpRequest.Status.CANCELED, None))

    def test_学生が決まったあとも確認してから取り消せる(self):
        r = self._create(status=HelpRequest.Status.ACCEPTED, helper=self.student)
        url = reverse("cancel_request", args=[r.pk])
        # 待機画面のボタン（学生が決まったことを知らない）からは、確認画面が出るだけ
        self.assertContains(self.client.post(url), "来てくれる予定です")
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.ACCEPTED)
        # 確認画面で取り消す
        self.assertContains(self.client.post(url, {"helper": self.student.pk}, follow=True),
                            "お願いを取り消しました。")
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.CANCELED)
        self.assertFalse(Cancellation.objects.exists())  # 学生のキャンセルには数えない
        # 学生には、どちらのタブでもお知らせが出る
        self.client.force_login(self.student)
        for tab in ["", "?tab=accepted"]:
            self.assertContains(self.client.get(reverse("student_home") + tab), "依頼した方の都合で取り消されました")

    def test_学生が到着したあとは取り消せない(self):
        r = self._create(status=HelpRequest.Status.ACCEPTED, helper=self.student,
                         checked_in_at=timezone.now())
        response = self.client.post(
            reverse("cancel_request", args=[r.pk]), {"helper": self.student.pk}, follow=True)
        self.assertContains(response, "取り消せませんでした")
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.ACCEPTED)

    def test_取り消された依頼の画面を学生が開いても404にならない(self):
        r = self._create(status=HelpRequest.Status.CANCELED, helper=self.student)
        self.client.force_login(self.student)
        for name in ["student_session_active", "student_review", "chat"]:
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=[r.pk]), follow=True)
                self.assertContains(response, "依頼した方の都合で取り消されました")
        self.assertEqual(self.client.post(reverse("check_in", args=[r.pk])).status_code, 302)
        r.refresh_from_db()
        self.assertIsNone(r.checked_in_at)

    def test_学生のアカウントが消えたら募集中に戻る(self):
        r = self._create(status=HelpRequest.Status.ACCEPTED, helper=self.student)
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        self.student.delete()
        r.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual((r.status, r.helper), (HelpRequest.Status.OPEN, None))
        self.assertEqual(done.status, HelpRequest.Status.DONE)

    def test_ほかの人の依頼は取り消せない(self):
        r = self._create(requester=self.other)
        self.assertEqual(self.client.post(reverse("cancel_request", args=[r.pk])).status_code, 404)
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.OPEN)

    def test_画面を開いただけでは取り消されない(self):
        r = self._create()
        self.assertContains(self.client.get(reverse("cancel_request", args=[r.pk])), "取り消しますか")
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.OPEN)

    def test_学生は取り消せない(self):
        r = self._create()
        self.client.force_login(self.student)
        self.client.post(reverse("cancel_request", args=[r.pk]))
        r.refresh_from_db()
        self.assertEqual(r.status, HelpRequest.Status.OPEN)

    # ---- これまでの記録
    def test_記録には終わった依頼と来てくれた学生が出る(self):
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        TalkTheme.objects.create(help_request=done, text="昔の家の明かりの話")
        self._create(title="買い物をお願いしたいです")  # まだ終わっていない
        response = self.client.get(reverse("elderly_history"))
        self.assertContains(response, "電球の交換をお願いしたいです")
        self.assertContains(response, "山田太郎 さん")
        self.assertContains(response, "東洋大学")
        self.assertContains(response, "昔の家の明かりの話")
        self.assertContains(response, f"完了（{self.start_day.month}月{self.start_day.day}日）")
        self.assertNotContains(response, "買い物をお願いしたいです")

    def test_記録にほかの人の依頼は出ない(self):
        self._create(title="ほかの人のお願い", requester=self.other,
                     status=HelpRequest.Status.DONE, helper=self.student)
        self.assertNotContains(self.client.get(reverse("elderly_history")), "ほかの人のお願い")

    def test_評価していなければありがとうボタン送っていれば星が出る(self):
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        review_url = reverse("elderly_review", args=[done.pk])
        self.assertContains(self.client.get(reverse("elderly_history")), f'href="{review_url}"')
        Review.objects.create(help_request=done, reviewer=self.senior, rating=4)
        response = self.client.get(reverse("elderly_history"))
        self.assertNotContains(response, f'href="{review_url}"')
        self.assertContains(response, "★★★★<span")

    # ---- もう一度頼む
    def test_記録からもう一度頼むへ行ける(self):
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        self.assertContains(self.client.get(reverse("elderly_history")),
                            f'href="{reverse("request_again", args=[done.pk])}"')

    def test_もう一度頼むと前回の内容が入った確認画面になる(self):
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        with mock.patch("team_project.views.timezone.localdate", return_value=date(2026, 11, 11)):
            response = self.client.get(reverse("request_again", args=[done.pk]))
        self.assertTemplateUsed(response, "elderly_request_confirm.html")
        self.assertContains(response, "前にお願いした内容")
        self.assertContains(response, 'value="電球の交換をお願いしたいです"')
        self.assertContains(response, 'value="東京都北区"')
        self.assertContains(response, 'value="2026-11-12"')   # 日にちは明日
        self.assertContains(response, 'value="14:00"')        # 時間帯は前回と同じ
        self.assertContains(response, 'value="16:00"')
        self.assertContains(response, f'action="{reverse("save_request")}"')

    def test_もう一度頼んで保存すると新しい依頼になる(self):
        done = self._create(status=HelpRequest.Status.DONE, helper=self.student)
        self.client.post(reverse("save_request"), {
            "title": done.title, "area": done.area, "address": "東京都北区赤羽台1-2-3",
            "date": (timezone.localdate() + timedelta(days=10)).isoformat(),
            "start_time": "14:00", "end_time": "16:00",
        })
        self.assertEqual(HelpRequest.objects.filter(title=done.title).count(), 2)
        new = HelpRequest.objects.latest("created_at")
        self.assertEqual((new.status, new.helper), (HelpRequest.Status.OPEN, None))

    def test_取り消した依頼も一覧からもう一度頼める(self):
        r = self._create(status=HelpRequest.Status.CANCELED)
        self.assertContains(self.client.get(reverse("my_requests")),
                            f'href="{reverse("request_again", args=[r.pk])}"')

    def test_ほかの人の依頼はもう一度頼めない(self):
        r = self._create(requester=self.other, status=HelpRequest.Status.DONE)
        self.assertEqual(
            self.client.get(reverse("request_again", args=[r.pk])).status_code, 404)


class LiveUpdateTests(TestCase):
    """自動更新: 相手の操作で「版」が変わり、画面がそれを確かめられる"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        start = timezone.now()
        self.help_request = HelpRequest.objects.create(
            title="電球の交換", area="東京都北区", start_at=start,
            end_at=start + timedelta(hours=1), requester=self.senior)

    def _version(self, user, kind, **params):
        self.client.force_login(user)
        response = self.client.get(reverse("live_version", args=[kind]), params)
        self.assertEqual(response.status_code, 200)
        return response.json()["version"]

    def test_ログインしていないとログイン画面へ(self):
        response = self.client.get(reverse("live_version", args=["senior"]))
        self.assertEqual(response.status_code, 302)

    def test_知らない種類は404(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("live_version", args=["unknown"]))
        self.assertEqual(response.status_code, 404)

    def test_何も変わらなければ版は同じ(self):
        self.assertEqual(self._version(self.senior, "senior"),
                         self._version(self.senior, "senior"))

    def test_学生が引き受けると高齢者の版が変わる(self):
        before = self._version(self.senior, "senior")
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[self.help_request.pk]))
        self.assertNotEqual(self._version(self.senior, "senior"), before)

    def test_引き受けられると学生の募集中一覧の版が変わる(self):
        before = self._version(self.student, "open")
        self.client.post(reverse("accept_request", args=[self.help_request.pk]))
        self.assertNotEqual(self._version(self.student, "open"), before)

    def test_新しい依頼が出ると募集中一覧の版が変わる(self):
        before = self._version(self.student, "open")
        HelpRequest.objects.create(
            title="買い物", area="東京都北区", start_at=timezone.now(),
            end_at=timezone.now() + timedelta(hours=1), requester=self.senior)
        self.assertNotEqual(self._version(self.student, "open"), before)

    def test_地域で絞り込んだ一覧はほかの地域の依頼では変わらない(self):
        before = self._version(self.student, "open", area="世田谷区")
        HelpRequest.objects.create(
            title="買い物", area="東京都北区", start_at=timezone.now(),
            end_at=timezone.now() + timedelta(hours=1), requester=self.senior)
        self.assertEqual(self._version(self.student, "open", area="世田谷区"), before)

    def test_高齢者が評価すると学生の引き受け一覧の版が変わる(self):
        self.client.force_login(self.student)
        self.client.post(reverse("accept_request", args=[self.help_request.pk]))
        self.client.post(reverse("check_in", args=[self.help_request.pk]))
        before = self._version(self.student, "student")
        self.client.force_login(self.senior)
        self.client.post(reverse("elderly_review", args=[self.help_request.pk]), {"rating": 5})
        self.assertNotEqual(self._version(self.student, "student"), before)

    def test_画面に自動更新の部品が入っている(self):
        pages = [
            (self.senior, reverse("elderly_request_status", args=[self.help_request.pk]), "senior"),
            (self.senior, reverse("my_requests"), "senior"),
            (self.student, reverse("student_home"), "open"),
            (self.student, reverse("student_home") + "?tab=accepted", "student"),
        ]
        for user, url, kind in pages:
            with self.subTest(url=url):
                self.client.force_login(user)
                response = self.client.get(url)
                self.assertContains(response, 'id="live-update"')
                self.assertContains(response, reverse("live_version", args=[kind]))
                self.assertContains(response, "js/live_update.js")


class ExpiredRequestTests(TestCase):
    """過ぎた日時の依頼は出せない・時間が過ぎても見つからなかった依頼は募集から外れる"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        now = timezone.now()
        # 昨日の依頼（募集中のまま時間が過ぎた）
        self.expired = HelpRequest.objects.create(
            title="昨日のお願い", area="東京都北区", requester=self.senior,
            start_at=now - timedelta(days=1), end_at=now - timedelta(days=1, hours=-2))
        # 明日の依頼
        self.future = HelpRequest.objects.create(
            title="明日のお願い", area="東京都北区", requester=self.senior,
            start_at=now + timedelta(days=1), end_at=now + timedelta(days=1, hours=2))

    # ---- 過ぎた日時は保存できない
    def _save(self, day, start="09:00", end="12:00"):
        self.client.force_login(self.senior)
        return self.client.post(reverse("save_request"), {
            "title": "電球の交換をお願いしたいです", "area": "東京都北区",
            "address": "東京都北区赤羽台1-2-3",
            "date": day.isoformat(), "start_time": start, "end_time": end,
        })

    def test_過ぎた日にちでは保存できない(self):
        response = self._save(timezone.localdate() - timedelta(days=1))
        self.assertContains(response, "過ぎた日時になっています。")
        self.assertEqual(HelpRequest.objects.filter(title="電球の交換をお願いしたいです").count(), 0)

    def test_今日でも過ぎた時間では保存できない(self):
        now = timezone.localtime()
        with mock.patch("django.utils.timezone.now",
                        return_value=now.replace(hour=15, minute=0, second=0, microsecond=0)):
            response = self._save(now.date(), "09:00", "12:00")
        self.assertContains(response, "過ぎた日時になっています。")

    def test_これからの日時なら保存できる(self):
        response = self._save(timezone.localdate() + timedelta(days=1))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(HelpRequest.objects.filter(title="電球の交換をお願いしたいです").exists())

    # ---- 時間が過ぎた依頼の扱い
    def test_期限切れかどうか(self):
        self.assertTrue(self.expired.is_expired)
        self.assertFalse(self.future.is_expired)
        # 引き受けられた依頼は、時間が過ぎても「見つからなかった」にはならない
        self.expired.status = HelpRequest.Status.ACCEPTED
        self.assertFalse(self.expired.is_expired)

    def test_学生の一覧に時間が過ぎた依頼は出ない(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_home"))
        self.assertContains(response, "明日のお願い")
        self.assertNotContains(response, "昨日のお願い")

    def test_時間が過ぎた依頼は引き受けられない(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("accept_request", args=[self.expired.pk]), follow=True)
        self.assertContains(response, "この依頼は希望の時間が過ぎています。")
        self.expired.refresh_from_db()
        self.assertEqual((self.expired.status, self.expired.helper), (HelpRequest.Status.OPEN, None))

    def test_時間が過ぎた依頼の詳細には引き受けボタンが出ない(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_request_detail", args=[self.expired.pk]))
        self.assertNotContains(response, reverse("accept_request", args=[self.expired.pk]))

    def test_高齢者の一覧では見つからなかったと出てもう一度頼める(self):
        self.client.force_login(self.senior)
        response = self.client.get(reverse("my_requests"))
        self.assertContains(response, "来られる学生が見つかりませんでした")
        self.assertContains(response, f'href="{reverse("request_again", args=[self.expired.pk])}"')

    def test_時間が過ぎた依頼は待っている数に入らない(self):
        self.client.force_login(self.senior)
        # 待っているのは明日の1件だけなので、その待機画面へ
        self.assertRedirects(self.client.get(reverse("elderly_status")),
                             reverse("elderly_request_status", args=[self.future.pk]))

    def test_時間が過ぎた依頼の待機画面は一覧へ(self):
        self.client.force_login(self.senior)
        self.assertRedirects(
            self.client.get(reverse("elderly_request_status", args=[self.expired.pk])),
            reverse("my_requests"))


class ElderlyHomeTests(TestCase):
    """高齢者ホーム: 名前で声をかける・待っているお願いを知らせる・ログアウトできる"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤一郎", area="東京都北区")
        self.client.force_login(self.senior)

    def _create(self, days, title="電球の交換", **kwargs):
        start = timezone.now() + timedelta(days=days)
        return HelpRequest.objects.create(
            title=title, area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2), **kwargs)

    def test_名前で声をかける(self):
        self.assertContains(self.client.get(reverse("elderly_home")), "佐藤一郎さん、こんにちは！")

    def test_待っているお願いがなければいまのお願いは出ない(self):
        self.assertNotContains(self.client.get(reverse("elderly_home")), "いまのお願い</h3>")

    def test_いまのお願いに時間切れと取り消しは出ない(self):
        waiting = self._create(1, title="明日のお願い")
        self._create(-3, title="時間が過ぎたお願い")
        self._create(3, title="取り消したお願い", status=HelpRequest.Status.CANCELED)
        response = self.client.get(reverse("elderly_home"))
        self.assertContains(response, "いまのお願い</h3>")
        self.assertContains(response, "明日のお願い")
        self.assertContains(response, f'href="{reverse("elderly_request_status", args=[waiting.pk])}"')
        self.assertNotContains(response, "時間が過ぎたお願い")
        self.assertNotContains(response, "取り消したお願い")

    def test_ログアウトボタンがあり押すとログアウトする(self):
        response = self.client.get(reverse("elderly_home"))
        self.assertContains(response, f'action="{reverse("logout")}"')
        self.assertNotContains(response, "役割選択に戻る")
        self.client.post(reverse("logout"))
        self.assertEqual(self.client.get(reverse("elderly_home")).status_code, 302)


class ChatTests(TestCase):
    """チャット: 依頼した高齢者と、引き受けた学生の2人だけが使える"""

    def setUp(self):
        self.senior = User.objects.create_user(username="senior", password="pass")
        SeniorProfile.objects.create(user=self.senior, name="佐藤花子", area="東京都北区")
        self.student = User.objects.create_user(username="student", password="pass")
        make_student(user=self.student, name="山田太郎", university="東洋大学")
        self.other = User.objects.create_user(username="other", password="pass")
        make_student(user=self.other, name="鈴木", university="他大学")
        start = timezone.now()
        self.help_request = HelpRequest.objects.create(
            title="電球の交換をお願いしたいです", area="東京都北区", requester=self.senior,
            start_at=start, end_at=start + timedelta(hours=2))
        self.url = reverse("chat", args=[self.help_request.pk])
        self.messages_url = reverse("chat_messages", args=[self.help_request.pk])

    def _accept(self):
        self.client.force_login(self.student)
        return self.client.post(reverse("accept_request", args=[self.help_request.pk]))

    def test_引き受けるとチャット画面が出る(self):
        response = self._accept()
        self.assertRedirects(response, self.url)
        response = self.client.get(self.url)
        self.assertContains(response, "佐藤花子さんとのチャット")
        self.assertContains(response, "電球の交換をお願いしたいです")

    def test_学生と高齢者でメッセージをやりとりできる(self):
        self._accept()
        self.assertRedirects(self.client.post(self.url, {"text": "山田です。よろしくお願いします"}),
                             self.url)
        self.client.force_login(self.senior)
        response = self.client.get(self.url)
        self.assertContains(response, "山田太郎さんとのチャット")
        self.assertContains(response, "山田です。よろしくお願いします")
        self.client.post(self.url, {"text": "お待ちしています"})
        self.assertEqual(
            list(ChatMessage.objects.values_list("sender__username", "text")),
            [("student", "山田です。よろしくお願いします"), ("senior", "お待ちしています")])

    def test_新しいメッセージだけを取ってこれる(self):
        self._accept()
        first = ChatMessage.objects.create(help_request=self.help_request, sender=self.student, text="1通目")
        ChatMessage.objects.create(help_request=self.help_request, sender=self.senior, text="2通目")
        data = self.client.get(self.messages_url, {"after": first.pk}).json()
        self.assertEqual([m["text"] for m in data["messages"]], ["2通目"])
        self.assertEqual(data["messages"][0]["name"], "佐藤花子")
        self.assertFalse(data["messages"][0]["mine"])
        self.assertTrue(data["can_send"])

    def test_メッセージの文章はHTMLとして動かない(self):
        self._accept()
        self.client.post(self.url, {"text": "<script>alert(1)</script>"})
        response = self.client.get(self.url)
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")

    def test_空のメッセージは送れない(self):
        self._accept()
        response = self.client.post(self.url, {"text": "  "})
        self.assertContains(response, "メッセージを入れてください。")
        self.assertFalse(ChatMessage.objects.exists())

    def test_引き受ける前は開けない(self):
        self.client.force_login(self.senior)
        self.assertRedirects(self.client.get(self.url), reverse("my_requests"))
        self.assertEqual(self.client.get(self.messages_url).status_code, 404)

    def test_ほかの学生は開けない(self):
        self._accept()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(self.messages_url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"text": "のぞき"}).status_code, 404)
        self.assertFalse(ChatMessage.objects.exists())

    def test_ログインしていないと開けない(self):
        self.assertRedirects(self.client.get(self.url), f"{reverse('login')}?next={self.url}")

    def test_完了したら読むだけになる(self):
        self._accept()
        self.client.post(self.url, {"text": "着きました"})
        HelpRequest.objects.update(status=HelpRequest.Status.DONE)
        response = self.client.get(self.url)
        self.assertContains(response, "着きました")
        self.assertContains(response, "メッセージは読むだけです")
        self.client.post(self.url, {"text": "もう一通"})
        self.assertEqual(ChatMessage.objects.count(), 1)
        self.assertFalse(self.client.get(self.messages_url).json()["can_send"])

    def test_高齢者の待機画面と学生の画面からチャットへ行ける(self):
        self._accept()
        self.assertContains(self.client.get(reverse("student_home") + "?tab=accepted"),
                            f'href="{self.url}"')
        self.assertContains(
            self.client.get(reverse("student_session_active", args=[self.help_request.pk])),
            f'href="{self.url}"')
        self.client.force_login(self.senior)
        response = self.client.get(reverse("elderly_request_status", args=[self.help_request.pk]))
        self.assertContains(response, f'href="{self.url}"')
