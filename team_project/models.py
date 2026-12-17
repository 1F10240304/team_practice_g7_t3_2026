from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class HelpRequest(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "募集中"
        ACCEPTED = "accepted", "引き受け済み"
        DONE = "done", "完了"
        CANCELED = "canceled", "取り消し"  # 高齢者が取り消した（学生が決まっていたら helper は残す）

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

    class LocationType(models.TextChoices):
        """作業する場所。家の中に入る依頼は、活動に慣れた学生だけが引き受けられる"""
        ENTRANCE = "entrance", "玄関先（家には入らない）"
        OUTDOOR = "outdoor", "外（庭の作業・買い物など）"
        PUBLIC = "public", "公民館などの公共の場所"
        INDOOR = "indoor", "家の中"

    # 分からないときは安全側（家の中）にしておく
    location_type = models.CharField(
        "作業する場所", max_length=10, choices=LocationType.choices, default=LocationType.INDOOR)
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
    # 安全チェック: 学生が「着きました」「無事に終わりました」を押した時刻
    checked_in_at = models.DateTimeField("到着した時刻", null=True, blank=True)
    checked_out_at = models.DateTimeField("終了した時刻", null=True, blank=True)
    # 引き受けた学生がキャンセルした日時（次の学生が引き受けると空に戻る。高齢者への知らせに使う）
    helper_released_at = models.DateTimeField("学生がキャンセルした日時", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_indoor(self):
        return self.location_type == self.LocationType.INDOOR

    @property
    def needs_safety_check(self):
        """到着したのに、終わりの時間を過ぎても「無事に終わりました」が押されていない"""
        return (self.checked_in_at is not None and self.checked_out_at is None
                and self.end_at <= timezone.now())

    # 到着の報告は、開始のこの時間前から受け付ける
    CHECK_IN_OPENS_BEFORE = timedelta(minutes=60)

    @property
    def check_in_opens_at(self):
        return self.start_at - self.CHECK_IN_OPENS_BEFORE

    @property
    def check_in_block(self):
        """「着きました」を記録できない理由（記録できるなら None）

        返す値: "status"（引き受け済みではない）/ "too_early"（開始の60分前より早い）
        """
        if self.status != self.Status.ACCEPTED or self.helper_id is None:
            return "status"
        if timezone.now() < self.check_in_opens_at:
            return "too_early"
        return None

    @property
    def completion_block(self):
        """依頼を完了にできない理由（完了にできるなら None）

        学生の完了報告・高齢者の評価・前のURL（complete_request）のすべてで、この条件を使う。
        条件を変えるときは、保存するときに使う completable() も一緒に直す。
        返す値: "status"（引き受け済みではない）/ "not_started"（開始の時刻の前）
                / "not_checked_in"（到着の記録がない）
        """
        if self.status != self.Status.ACCEPTED or self.helper_id is None:
            return "status"
        if timezone.now() < self.start_at:
            return "not_started"
        if self.checked_in_at is None:
            return "not_checked_in"
        return None

    @classmethod
    def completable(cls):
        """完了にできる依頼（completion_block が None になるものと同じ条件）"""
        return cls.objects.filter(
            status=cls.Status.ACCEPTED, helper__isnull=False,
            start_at__lte=timezone.now(), checked_in_at__isnull=False)

    @property
    def can_cancel(self):
        """高齢者が取り消せるか（募集中か、引き受けた学生がまだ到着していないとき）"""
        if self.status == self.Status.OPEN:
            return not self.is_expired
        return self.status == self.Status.ACCEPTED and self.checked_in_at is None

    @property
    def can_thank(self):
        """高齢者が「ありがとう」（評価）を送れるか。

        送ると依頼が完了になるので、完了にできるとき（学生が「着きました」を押していて、
        開始の時刻を過ぎている）か、もう完了しているときだけ送れる。
        """
        if self.status == self.Status.DONE:
            return self.helper_id is not None
        return self.completion_block is None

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
    # 安心講習（ルールの確認クイズ）に合格した時刻。合格するまで依頼を引き受けられない
    training_completed_at = models.DateTimeField("安心講習の合格日時", null=True, blank=True)
    # 学生証の画像。公開URLでは配らず、運営（スタッフ）だけが見られる
    student_id_card = models.FileField("学生証", upload_to="student_ids/", blank=True)
    id_verified = models.BooleanField("学生証を確認済み", default=False)
    # 運営が差し戻した理由（学生に見せる）。空でなければ、学生の再提出を待っている
    id_reject_reason = models.CharField("学生証を差し戻した理由", max_length=100, blank=True)
    # 違和感レポートが重なったとき、運営が確認するまで引き受けを止める
    is_restricted = models.BooleanField("利用を制限中", default=False)

    def __str__(self):
        return self.name


class SeniorProfile(models.Model):
    """高齢者のプロフィール"""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField("名前", max_length=50)
    area = models.CharField("住んでいる地域", max_length=100)
    introduction = models.TextField("自己紹介", blank=True)
    needs = models.TextField("頼みたいこと", blank=True)
    # 依頼が終わったら、ここに活動報告のメールを送る（なければ送らない）
    family_email = models.EmailField("ご家族のメールアドレス", blank=True)
    # 違和感レポートが重なったとき、運営が確認するまで依頼を一覧に出さない
    is_restricted = models.BooleanField("利用を制限中", default=False)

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


class SafetyReport(models.Model):
    """非公開の安心チェック（運営だけが見る。依頼した高齢者には絶対に表示しない）"""
    class Level(models.TextChoices):
        SAFE = "safe", "問題なく安全だった"
        CAUTION = "caution", "少し配慮が必要だった"
        UNSAFE = "unsafe", "危険や強い違和感を感じた"

    help_request = models.ForeignKey(
        HelpRequest, verbose_name="依頼", on_delete=models.CASCADE, related_name="safety_reports")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="報告した人",
        on_delete=models.CASCADE, related_name="safety_reports_written")
    # 報告された相手（学生の報告なら、依頼した高齢者）
    target = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="報告された人",
        on_delete=models.CASCADE, related_name="safety_reports_received")
    level = models.CharField("安心チェック", max_length=10, choices=Level.choices)
    note = models.TextField("気になったこと", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["help_request", "reporter"],
                                    name="unique_safety_report_per_request"),
        ]

    def __str__(self):
        return f"{self.help_request.title}（{self.get_level_display()}）"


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
    # 体調不良など、やむを得ない事情。記録は残すが、キャンセル率・直前キャンセルの回数には数えない
    is_unavoidable = models.BooleanField("やむを得ない事情", default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student}（{'直前' if self.is_last_minute else '通常'}）"
