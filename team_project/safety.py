"""安心・安全のしくみ（安心ルール・講習クイズ・引き受けの条件・違和感レポート・家族への報告）"""
from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone

from .models import Cancellation, HelpRequest, SafetyReport, SeniorProfile, StudentProfile

# 活動中の画面と講習ページに出す「安心ルール」
SAFETY_RULES = [
    ("🚪", "家に入るときは、玄関のドアを少し開けておく"),
    ("💴", "現金・通帳・カード・印鑑にはさわらない。預からない"),
    ("📝", "頼まれていない作業や、契約・サインはしない"),
    ("🚫", "身の危険や違和感があれば、その場ですぐ中断してよい"),
    ("📞", "困ったときは、ひとりで抱えずに運営へ連絡する"),
]

# 安心講習の確認クイズ（answer は正しい選択肢の番号）
TRAINING_QUIZ = [
    {
        "question": "高齢者の家で作業するとき、玄関のドアはどうしますか？",
        "choices": ["しっかり閉めて鍵をかける", "少し開けておく", "どちらでもよい"],
        "answer": 1,
    },
    {
        "question": "「このお金で買い物してきて」と財布を渡されました。どうしますか？",
        "choices": ["預かって買い物に行く", "アプリのルールなので、お金は預からずに断る", "中身を確認してから預かる"],
        "answer": 1,
    },
    {
        "question": "作業中に身の危険や強い違和感を感じました。どうしますか？",
        "choices": ["依頼なので最後まで続ける", "その場で中断して、運営に知らせる", "終わってから考える"],
        "answer": 1,
    },
]

def indoor_unlock_count():
    """家の中の依頼を引き受けられるようになる、完了した依頼の数（settings で変えられる）"""
    return getattr(settings, "SAFETY_INDOOR_UNLOCK_DONE_COUNT", 1)


def restrict_report_count():
    """違う人から「配慮が必要・危険」の報告がこの数そろったら、自動で利用を制限する"""
    return getattr(settings, "SAFETY_RESTRICT_REPORT_COUNT", 2)


def grade_quiz(post_data):
    """講習クイズを採点する。まちがえた問題の番号のリストを返す（空なら合格）"""
    wrong = []
    for i, q in enumerate(TRAINING_QUIZ):
        if post_data.get(f"q{i}") != str(q["answer"]):
            wrong.append(i)
    return wrong


def done_count(user):
    """学生が完了した依頼の数"""
    return HelpRequest.objects.filter(helper=user, status=HelpRequest.Status.DONE).count()


def indoor_unlocked(user):
    """家の中の依頼を引き受けられるか"""
    return done_count(user) >= indoor_unlock_count()


def accept_block_reason(profile, help_request, indoor_ok=None):
    """学生がこの依頼を引き受けられない理由（引き受けられるなら None）

    返す値: "training"（講習がまだ）/ "id"（学生証をまだ送っていない・差し戻された）
            / "id_waiting"（学生証を運営が確認中）/ "restricted"（利用制限中）
            / "indoor"（家の中の依頼はまだ解禁されていない）
    一覧でたくさんの依頼を調べるときは、indoor_ok を先に計算して渡すと速い。
    """
    if profile.is_restricted:
        return "restricted"
    if profile.training_completed_at is None:
        return "training"
    if not profile.id_verified:
        waiting = profile.student_id_card and not profile.id_reject_reason
        return "id_waiting" if waiting else "id"
    if indoor_ok is None:
        indoor_ok = indoor_unlocked(profile.user)
    if help_request.is_indoor and not indoor_ok:
        return "indoor"
    return None


def block_message(reason):
    """引き受けられない理由を、学生に見せる文章にする（理由がなければ空）"""
    return {
        "training": "依頼を引き受ける前に、安心講習（5分）を受けてください。",
        "id": "学生証の確認が終わると、依頼を引き受けられます。マイページから学生証を登録してください。",
        "id_waiting": "学生証を運営が確認しています。確認が終わると、依頼を引き受けられます。",
        "restricted": "現在、運営の確認中のため依頼を引き受けられません。",
        "indoor": f"家の中での依頼は、玄関先・外での活動を{indoor_unlock_count()}件終えると引き受けられます。",
    }.get(reason, "")


def _time_text(moment):
    """画面に出す日時（例: 6/3 09:00）"""
    local = timezone.localtime(moment)
    return f"{local.month}/{local.day} {local:%H:%M}"


def check_in_message(help_request):
    """「着きました」を記録できない理由を、学生に見せる文章にする（記録できるなら空）"""
    return {
        "status": "この依頼には、到着を記録できません。",
        "too_early": f"「着きました」は、開始の60分前（{_time_text(help_request.check_in_opens_at)}）から押せます。",
    }.get(help_request.check_in_block, "")


def completion_message(help_request):
    """完了報告を送れない理由を、学生に見せる文章にする（送れるなら空）"""
    return {
        "status": "この依頼は、完了報告を送れません。",
        "not_started": f"完了報告は、開始の時刻（{_time_text(help_request.start_at)}）を過ぎてから送れます。",
        "not_checked_in": "完了報告の前に、先に「着きました」を押してください。",
    }.get(help_request.completion_block, "")


def thank_message(help_request):
    """「ありがとう」をまだ送れない理由を、高齢者に見せる文章にする（送れるなら空）"""
    return {
        "status": "このお願いには、「ありがとう」を送れません。",
        "not_started": f"お願いの時間（{_time_text(help_request.start_at)}）になったら、ここから「ありがとう」を送れます。",
        "not_checked_in": "学生さんが来たら、学生さんに「着きました」のボタンを押してもらってください。"
                          "そのあと、ここから「ありがとう」を送れます。",
    }.get(help_request.completion_block, "")


# 学生証と照らし合わせる項目。確認済みの学生がこれを変えたら、学生証の確認をやり直す
_ID_FIELDS = ("name", "university")
# 差し戻しと同じ扱いにする。新しい学生証が送られるまで、運営の確認待ちには出ない（前の学生証では承認できない）
ID_RECHECK_REASON = "名前または大学・学年が変わったため、学生証の確認がやり直しになりました。"


def id_recheck_changes(profile):
    """profile の名前・大学を保存すると確認済みの学生証と合わなくなるとき、一緒に保存する変更（合うなら空）

    必ず lock_profile() のあと、profile を保存する前に呼ぶ。
    """
    verified = StudentProfile.objects.filter(pk=profile.pk, id_verified=True).first()
    if verified is None or all(
            getattr(verified, f).strip() == getattr(profile, f).strip() for f in _ID_FIELDS):
        return {}
    return {"id_verified": False, "id_reject_reason": ID_RECHECK_REASON}


def save_profile(user, form):
    """マイページの編集を保存する。学生証の確認がやり直しになったら True

    保存するのはフォームの項目だけ。全部の項目を保存すると、画面を開いているあいだに変わった
    利用制限・学生証の承認・講習の合格を、読み込んだときの古い値に戻してしまう。
    """
    profile = form.instance  # 入力された内容が入っている（まだ保存していない）
    changes = {name: form.cleaned_data[name] for name in form.fields}
    with transaction.atomic():
        lock_profile(user)
        recheck = id_recheck_changes(profile) if isinstance(profile, StudentProfile) else {}
        type(profile).objects.filter(pk=profile.pk).update(**changes, **recheck)
    return bool(recheck)


def can_report(user, help_request):
    """学生が、この依頼について違和感レポートを送れるか（依頼の進み具合は関係ない）

    送れるのは、今の担当の学生（完了・取り消しのあとも helper に残る）と、
    引き受けたあと自分でキャンセルした学生（Cancellation に記録がある）だけ。
    """
    if help_request.requester_id is None:
        return False
    return (help_request.helper_id == user.pk
            or Cancellation.objects.filter(student=user, help_request=help_request).exists())


def is_concern(report):
    """「配慮が必要・危険」の報告か（報告がない・「問題なし」なら False）"""
    return report is not None and report.level != SafetyReport.Level.SAFE


def save_report(help_request, reporter, target, level, note="", keep_concern=False):
    """違和感レポートを保存し、報告が重なった相手は自動で利用を制限する

    1つの依頼につき、1人1件。送り直すと新しい内容になり、前の内容は管理画面の「履歴」に残る。
    keep_concern=True（完了報告から呼ぶとき）は、すでにある「配慮が必要・危険」の報告を変えない。
    古い画面から「問題なし」が送られて、危険の報告が消えるのを防ぐため。
    制限を調べるのは、新しく「配慮が必要・危険」になったときだけ。運営が制限を解除したあとに、
    同じ報告を書き直しただけで、また制限されないようにするため。
    """
    with transaction.atomic():
        # 報告を読む前に順番待ちにする。このあとの「読む → 保存 → 人数を数える」に、ほかの報告は割り込めない
        lock_profile(target)
        report, created = SafetyReport.objects.get_or_create(
            help_request=help_request, reporter=reporter,
            defaults={"target": target, "level": level, "note": note},
        )
        was_concern = not created and is_concern(report)
        if was_concern and keep_concern:
            return report
        if not created and (report.level, report.note) != (level, note):
            _keep_history(report)
            report.target, report.level, report.note = target, level, note
            report.created_at = timezone.now()  # 一覧で、新しい報告として上に出す
            report.save()
        if level != SafetyReport.Level.SAFE and not was_concern:
            _restrict_if_needed(target)
    return report


def lock_profile(user):
    """同じ人についての操作（報告・プロフィールの保存・引き受け）を1つずつ処理するために、プロフィールの行をロックする

    値を変えない UPDATE を使う。PostgreSQL ではその行が、SQLite ではデータベース全体の書き込みが、
    トランザクションの終わりまで順番待ちになる（select_for_update は SQLite では何もしない）。
    必ずトランザクションの中で、報告やプロフィールを読む前に呼ぶ。
    """
    for model in (SeniorProfile, StudentProfile):
        model.objects.filter(user=user).update(is_restricted=F("is_restricted"))


def _keep_history(report):
    """書き直す前の報告を、管理画面の「履歴」に残す（運営だけが見られる）"""
    LogEntry.objects.create(
        user_id=report.reporter_id, action_flag=CHANGE, object_id=str(report.pk),
        content_type=ContentType.objects.get_for_model(SafetyReport), object_repr=str(report)[:200],
        change_message=f"書き直す前の報告（{_time_text(report.created_at)}）: "
                       f"{report.get_level_display()} / {report.note}",
    )


def _restrict_if_needed(target):
    """違う人からの「配慮が必要・危険」の報告がそろったら、利用を制限する"""
    reporters = (SafetyReport.objects.filter(target=target)
                 .exclude(level=SafetyReport.Level.SAFE)
                 .aggregate(n=Count("reporter", distinct=True))["n"])
    if reporters >= restrict_report_count():
        SeniorProfile.objects.filter(user=target).update(is_restricted=True)
        StudentProfile.objects.filter(user=target).update(is_restricted=True)


def caution_count(target):
    """この人について「配慮が必要・危険」と報告された数（中身は見せず、数だけ使う）"""
    return SafetyReport.objects.filter(target=target).exclude(level=SafetyReport.Level.SAFE).count()


def notify_family(help_request):
    """依頼が終わったことを、高齢者が登録したご家族へメールで知らせる"""
    senior = SeniorProfile.objects.filter(user=help_request.requester).first()
    if senior is None or not senior.family_email:
        return
    student = StudentProfile.objects.filter(user=help_request.helper).first()
    student_text = f"{student.university}の{student.name}さん" if student else "学生"
    lines = [
        f"{senior.name}さんのご家族さま",
        "",
        f"{student_text}が「{help_request.title}」を完了しました。",
    ]
    if help_request.checked_in_at and help_request.checked_out_at:
        lines.append(f"到着 {timezone.localtime(help_request.checked_in_at):%m/%d %H:%M}"
                     f" ／ 終了 {timezone.localtime(help_request.checked_out_at):%H:%M}")
    lines += ["", "このメールは「ここにいるよ」から自動で送っています。"]
    send_mail(
        subject=f"【ここにいるよ】{senior.name}さんの依頼が完了しました",
        message="\n".join(lines),
        from_email=None,
        recipient_list=[senior.family_email],
        fail_silently=True,
    )
