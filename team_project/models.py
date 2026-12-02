from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class HelpRequest(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "募集中"
        ACCEPTED = "accepted", "引き受け済み"
        DONE = "done", "完了"
        CANCELED = "canceled", "取り消し"  # 高齢者が募集中に取り消した

    title = models.CharField("依頼内容", max_length=100)   # 例: 電球の交換をお願いしたいです
    area = models.CharField("地域", max_length=50)          # 例: 東京都世田谷区
    # くわしい住所。引き受けた学生にだけ見せる（募集中の一覧には出さない）
    # 前からある依頼には住所がないので、データベース上は空でもよいことにする
    address = models.CharField("住所", max_length=200, blank=True)  # 例: 東京都世田谷区〇〇1-2-3
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    start_at = models.DateTimeField("希望開始")
    end_at = models.DateTimeField("希望終了")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    # 依頼を引き受けた学生（募集中のあいだは空）
    helper = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="引き受けた学生",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="helped_requests",
    )
    # 依頼を出した高齢者
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="依頼した高齢者",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="help_requests",
    )
    # 引き受けた学生が、完了報告で書く「今日教わったこと・気づき」
    learning_memo = models.TextField("学びメモ", blank=True)
    # 引き受けた学生がキャンセルした日時（次の学生が引き受けると空に戻る。高齢者への知らせに使う）
    helper_released_at = models.DateTimeField("学生がキャンセルした日時", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_expired(self):
        """募集中のまま、希望の終わりの時間が過ぎた（来られる学生が見つからなかった）"""
        return self.status == self.Status.OPEN and self.end_at <= timezone.now()


class StudentProfile(models.Model):
    """学生のプロフィール"""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField("名前", max_length=50)
    university = models.CharField("大学・学年", max_length=100)
    introduction = models.TextField("自己紹介", blank=True)
    skills = models.TextField("できること", blank=True)

    def __str__(self):
        return self.name


class SeniorProfile(models.Model):
    """高齢者のプロフィール"""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField("名前", max_length=50)
    area = models.CharField("住んでいる地域", max_length=100)
    introduction = models.TextField("自己紹介", blank=True)
    needs = models.TextField("頼みたいこと", blank=True)

    def __str__(self):
        return self.name


class TalkTheme(models.Model):
    """依頼が完了したときに作る、学生と高齢者の会話のきっかけ（トークテーマ）"""
    help_request = models.OneToOneField(
        HelpRequest,
        verbose_name="依頼",
        on_delete=models.CASCADE,
        related_name="talk_theme",
    )
    text = models.TextField("トークテーマ")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.text


class Review(models.Model):
    """依頼が終わったあとの評価（高齢者 → 学生、学生 → 高齢者のどちらにも使う）"""
    help_request = models.ForeignKey(
        HelpRequest,
        verbose_name="依頼",
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    # 評価を書いた人
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="評価した人",
        on_delete=models.CASCADE,
        related_name="reviews_written",
    )
    rating = models.PositiveSmallIntegerField(
        "評価", validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField("ひとこと", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # 同じ人が同じ依頼を二度評価できないようにする
            models.UniqueConstraint(fields=["help_request", "reviewer"],
                                    name="unique_review_per_request"),
        ]

    def __str__(self):
        return f"{self.help_request.title}（★{self.rating}）"


class ChatMessage(models.Model):
    """依頼ごとのチャット（依頼した高齢者と、引き受けた学生の2人だけが使う）"""
    help_request = models.ForeignKey(
        HelpRequest,
        verbose_name="依頼",
        on_delete=models.CASCADE,
        related_name="chat_messages",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="送った人",
        on_delete=models.CASCADE,
        related_name="chat_messages",
    )
    text = models.TextField("メッセージ", max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return self.text[:20]


class Cancellation(models.Model):
    """引き受けた学生がキャンセルした記録（キャンセル率・直前キャンセルの回数に使う）"""
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="キャンセルした学生",
        on_delete=models.CASCADE,
        related_name="cancellations",
    )
    # 依頼が消えても、学生のキャンセルの記録は残す
    help_request = models.ForeignKey(
        HelpRequest,
        verbose_name="依頼",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cancellations",
    )
    is_last_minute = models.BooleanField("直前キャンセル", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student}（{'直前' if self.is_last_minute else '通常'}）"
