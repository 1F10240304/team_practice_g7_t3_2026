import functools
import hashlib
import re
from datetime import date, time, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from .forms import (HelpRequestForm, IncidentReportForm, LearningMemoForm, ReviewForm, SafetyReportForm,
                    SeniorProfileForm, SeniorSignupForm, StudentIdCardForm, StudentIdRejectForm, StudentProfileForm,
                    StudentSignupForm)
from . import ai, geo, safety
from .models import (Cancellation, ChatMessage, HelpRequest, Review, SafetyReport, SeniorProfile,
                     StudentProfile, TalkTheme)


def _open_requests(area):
    """募集中の依頼（地域が指定されていれば絞り込む）"""
    help_requests = HelpRequest.objects.filter(
        status=HelpRequest.Status.OPEN, end_at__gt=timezone.now(),  # 時間が過ぎたものは出さない
    ).exclude(
        # 違和感レポートが重なった方の依頼は、運営が確認するまで出さない
        requester__seniorprofile__is_restricted=True,
    ).order_by("start_at")
    if area:
        help_requests = help_requests.filter(area__icontains=area)
    return help_requests


# ===== 自動更新（ポーリング） =====
# 画面のJS（static/js/live_update.js）が数秒ごとに live_version を呼び、
# 返ってくる「版」が開いたときと変わっていたら、ページを読み込み直す。
# 版は、相手の操作で変わる部分（依頼の状態・引き受けた学生・評価）だけから作る。

def _live_version(user, kind, area=""):
    """画面に出ている内容の「版」を返す（kind が不明なら None）"""
    if kind == "senior":
        # 高齢者: 自分の依頼の状態・引き受けた学生・送った評価
        data = [
            list(HelpRequest.objects.filter(requester=user).order_by("pk")
                 .values_list("pk", "status", "helper_id")),
            list(Review.objects.filter(reviewer=user).order_by("help_request_id")
                 .values_list("help_request_id", flat=True)),
        ]
    elif kind == "open":
        # 学生のホーム: 募集中の依頼が増えた・減った、引き受けた依頼が取り消された
        data = [
            list(_open_requests(area).order_by("pk").values_list("pk", flat=True)),
            list(HelpRequest.objects.filter(helper=user).order_by("pk").values_list("pk", "status")),
        ]
    elif kind == "student":
        # 学生の引き受けた依頼: 状態が変わった（高齢者の評価で完了になった など）
        data = list(HelpRequest.objects.filter(helper=user).order_by("pk")
                    .values_list("pk", "status"))
    else:
        return None
    return hashlib.sha1(repr(data).encode()).hexdigest()[:16]


def _live(request, kind, area=""):
    """テンプレートに渡す自動更新の情報（確認先のURLと、今の版）"""
    url = reverse("live_version", args=[kind])
    if area:
        url += "?" + urlencode({"area": area})
    return {"url": url, "version": _live_version(request.user, kind, area)}


@login_required
def live_version(request, kind):
    """自動更新用: 今の版だけを返す（ページ全体より軽い）"""
    version = _live_version(request.user, kind, request.GET.get("area", ""))
    if version is None:
        raise Http404
    return JsonResponse({"version": version})


# ===== 開いたままの画面から操作されたとき =====

def _stale_response(request, pk):
    """自分が関わっていた依頼なら、理由を伝えて一覧へ戻す（関係のない依頼なら None）"""
    help_request = HelpRequest.objects.filter(pk=pk).first()
    if help_request is None:
        return None
    if help_request.requester_id == request.user.pk:
        messages.info(request, "お願いの状態が変わったため、この画面は開けません。")
        return redirect("my_requests")
    if help_request.helper_id == request.user.pk:
        if help_request.status == HelpRequest.Status.CANCELED:
            messages.info(request, "この依頼は、依頼した方の都合で取り消されました。")
        else:
            messages.info(request, "依頼の状態が変わったため、この画面は開けません。")
        return redirect(_student_accepted_url())
    if Cancellation.objects.filter(student=request.user, help_request=help_request).exists():
        messages.info(request, "この依頼の引き受けは、すでにキャンセルしています。")
        return redirect("student_home")
    return None


def _handle_stale(view):
    """取り消し・完了などで開けなくなった画面を、404 ではなくお知らせつきで一覧へ戻す

    関係のない人には、これまでどおり 404 を返す。
    """
    @functools.wraps(view)
    def wrapper(request, pk):
        try:
            return view(request, pk)
        except Http404:
            if response := _stale_response(request, pk):
                return response
            raise
    return wrapper


@login_required
def request_list(request):
    """前の「近くの依頼」のURL。同じ一覧が学生ホームにあるので、そちらへ移す"""
    return redirect("student_home")


@require_POST
@login_required
def accept_request(request, pk):
    """依頼を引き受ける（POSTのみ・ログインした学生だけ）"""
    if _role(request.user) != "student":
        # 学生以外は引き受けられないので、自分のホームへ戻す
        return redirect("home")

    help_request = get_object_or_404(HelpRequest, pk=pk)
    # 安心講習・学生証の確認・家の中の依頼の解禁がそろっているときだけ引き受けられる
    # 募集中で時間が過ぎていないときだけ更新する。2人が同時に押しても、引き受けられるのは1人だけ
    # 利用制限中の方の依頼は、運営が確認するまで引き受けられない（一覧に出ないのと同じ扱い）
    with transaction.atomic():
        # 条件を確かめてから引き受けるまでのあいだに、学生証の確認がやり直しになったり、制限されたりしないようにする
        safety.lock_profile(request.user)
        block = safety.accept_block_reason(StudentProfile.objects.get(user=request.user), help_request)
        accepted = not block and HelpRequest.objects.filter(
            pk=pk, status=HelpRequest.Status.OPEN, end_at__gt=timezone.now(),
        ).exclude(
            requester__seniorprofile__is_restricted=True,
        ).update(status=HelpRequest.Status.ACCEPTED, helper=request.user,
                 helper_released_at=None)
    if block:
        messages.info(request, safety.block_message(block))
        if block == "training":
            return redirect(reverse("student_training") + "?" + urlencode(
                {"next": reverse("student_request_detail", args=[pk])}))
        return redirect("student_home")
    if not accepted:
        if _requester_restricted(help_request):
            messages.info(request, "この依頼は、現在引き受けられません。")
        elif help_request.is_expired:
            messages.info(request, "この依頼は希望の時間が過ぎています。")
        else:
            messages.info(request, "この依頼はすでに引き受けられています。")
        return redirect("student_home")
    # 引き受けたら、依頼した高齢者とのチャット画面を表示する
    return redirect("chat", pk=pk)


# AI が使えないときのトークテーマ（依頼の内容に合わせて選ぶ）
_DEFAULT_TALK_THEMES = [
    ("電球", "昔の家の明かりや、思い出に残っている家の話を聞かせてください"),
    ("買い物", "昔よく行ったお店や、好きだった食べ物の話を聞かせてください"),
    ("掃除", "家の中で一番好きな場所や、大切にしている物の話を聞かせてください"),
    ("スマホ", "若いころの連絡の取り方や、手紙の思い出を聞かせてください"),
    ("庭", "育てたことのある花や野菜の話を聞かせてください"),
]
_FALLBACK_TALK_THEME = "最近うれしかったことや、若いころの思い出を聞かせてください"


def _talk_theme_text(help_request, use_ai=True):
    """依頼のトークテーマの文章を作る。

    use_ai=True なら ai.generate_talk_theme(title) で作り、使えないとき・失敗したときは
    上の決まった文章から選ぶ。AIは時間がかかるので、画面を開くたびには呼ばず、
    _saved_talk_theme() で1回だけ作って保存したものを使う。
    """
    if use_ai:
        try:
            text = ai.generate_talk_theme(help_request.title)
        except Exception:
            text = ""
        if isinstance(text, str) and text.strip():
            return text.strip()

    for keyword, theme in _DEFAULT_TALK_THEMES:
        if keyword in help_request.title:
            return theme
    return _FALLBACK_TALK_THEME


def _saved_talk_theme(help_request):
    """依頼のトークテーマ（なければAIで1回だけ作って保存する）"""
    theme, _ = TalkTheme.objects.get_or_create(
        help_request=help_request,
        # 関数で渡すと、まだ保存されていないときだけ呼ばれる（保存済みならAIを呼ばない）
        defaults={"text": lambda: _talk_theme_text(help_request)},
    )
    return theme.text


@require_POST
@login_required
@_handle_stale
def complete_request(request, pk):
    """引き受けた依頼を完了にして、トークテーマを作る（POSTのみ・引き受けた学生本人だけ）"""
    # 自分が引き受けていて、引き受け済みの依頼だけを完了にできる
    help_request = get_object_or_404(
        HelpRequest, pk=pk, helper=request.user, status=HelpRequest.Status.ACCEPTED
    )
    if help_request.completion_block:
        return _completion_blocked(request, help_request)
    _saved_talk_theme(help_request)
    if not _finish_request(help_request):
        return redirect("student_session_active", pk=pk)
    return redirect(_student_accepted_url())


def _completion_blocked(request, help_request):
    """まだ完了にできない理由を学生に伝えて、活動中の画面（到着のボタンがある）へ戻す"""
    messages.info(request, safety.completion_message(help_request))
    return redirect("student_session_active", pk=help_request.pk)


def _finish_request(help_request):
    """依頼を完了にする（学生の完了・高齢者の評価のどちらからも呼ぶ）。完了になっていれば True

    状態を「完了」に変えるのはここだけ。完了の条件（HelpRequest.completable）を満たす依頼だけを
    更新するので、AIを待つあいだに取り消された依頼などは完了にならず、False を返す。
    相手が先に完了にしていたときは、何も変えずに True を返す（評価やメモは保存できる）。

    トークテーマは、呼ぶ側が先に _saved_talk_theme() で作っておく。
    ここでAIを待つと、そのあいだデータベースがほかの人の操作を受け付けられなくなるため。
    """
    with transaction.atomic():
        finished = HelpRequest.completable().filter(
            pk=help_request.pk, helper=help_request.helper_id,
        ).update(status=HelpRequest.Status.DONE)
        if finished:
            # 保存が確定してから、ご家族へ活動報告を送る
            transaction.on_commit(lambda: safety.notify_family(help_request))
        elif not HelpRequest.objects.filter(
                pk=help_request.pk, helper=help_request.helper_id,
                status=HelpRequest.Status.DONE).exists():
            return False
    help_request.status = HelpRequest.Status.DONE
    return True


def _role(user):
    """ユーザーの役割（"student" / "senior"、なければ None）"""
    if StudentProfile.objects.filter(user=user).exists():
        return "student"
    if SeniorProfile.objects.filter(user=user).exists():
        return "senior"
    return None


def _mypage_url_name(user):
    """ユーザーの役割に応じたマイページのURL名（役割がなければ None）"""
    return {"student": "student_mypage", "senior": "senior_mypage"}.get(_role(user))


def _home_url_name(user):
    """ユーザーの役割に応じたホームのURL名（役割がなければ None）"""
    return {"student": "student_home", "senior": "elderly_home"}.get(_role(user))


def select_role(request):
    """新規登録: 学生か高齢者かを選ぶ"""
    if request.user.is_authenticated and _mypage_url_name(request.user):
        return redirect("mypage")
    return render(request, "select_role.html")


def _signup(request, profile_form_class, template_name):
    """アカウントとプロフィールを同時に作る（学生・高齢者で共通の処理）"""
    if request.user.is_authenticated and _mypage_url_name(request.user):
        return redirect("mypage")

    if request.method == "POST":
        user_form = UserCreationForm(request.POST)
        profile_form = profile_form_class(request.POST)
        if user_form.is_valid() and profile_form.is_valid():
            with transaction.atomic():
                user = user_form.save()
                profile = profile_form.save(commit=False)
                profile.user = user
                profile.save()
            login(request, user)
            return redirect("home")
    else:
        user_form = UserCreationForm()
        profile_form = profile_form_class()

    return render(request, template_name, {
        "user_form": user_form,
        "profile_form": profile_form,
    })


def student_signup(request):
    return _signup(request, StudentSignupForm, "student_signup.html")


def senior_signup(request):
    return _signup(request, SeniorSignupForm, "senior_signup.html")


@login_required
def home(request):
    """役割に応じたホームへ振り分ける（役割がなければ、運営は学生証の確認へ、ほかは新規登録へ）"""
    fallback = "staff_student_ids" if request.user.is_staff else "select_role"
    return redirect(_home_url_name(request.user) or fallback)


@login_required
def student_home(request):
    """学生ホーム: タブで「受付中の依頼」と「引き受けた依頼」を切り替える

    ?tab=open（省略時）… 募集中の依頼を探して引き受ける
    ?tab=accepted     … 自分が引き受けた依頼（これからの依頼と完了した依頼）
    """
    profile = StudentProfile.objects.filter(user=request.user).first()
    if profile is None:
        # 役割が違うページを開いたときは、自分のホームへ戻す
        return redirect("home")

    tab = "accepted" if request.GET.get("tab") == "accepted" else "open"
    my_requests = HelpRequest.objects.filter(helper=request.user).select_related(
        "talk_theme").order_by("start_at")
    accepted_requests = my_requests.filter(status=HelpRequest.Status.ACCEPTED)
    context = {
        "profile": profile,
        "tab": tab,
        # タブのバッジに出す「これからの依頼」の件数
        "accepted_count": accepted_requests.count(),
        # 高齢者が取り消した依頼は、予定の時間が過ぎるまで知らせる
        "canceled_requests": my_requests.filter(
            status=HelpRequest.Status.CANCELED, end_at__gt=timezone.now()),
    }
    if tab == "accepted":
        context.update({
            "accepted_requests": accepted_requests,
            "done_requests": my_requests.filter(status=HelpRequest.Status.DONE).annotate(
                # 自分がもう高齢者に評価を送ったか（まだなら「評価を送る」リンクを出す）
                reviewed=Exists(Review.objects.filter(
                    help_request=OuterRef("pk"), reviewer=request.user)),
            ),
            "live": _live(request, "student"),
        })
    else:
        area = request.GET.get("area", "")
        # 基準の場所からの距離・空き時間で絞り込む（条件がなければ全部）
        search = geo.search_params(request.GET)
        help_requests = geo.filter_requests(list(_open_requests(area)), search)
        # 引き受けられない依頼には、理由（講習がまだ・家の中はまだ など）を付けて表示する
        indoor_ok = safety.indoor_unlocked(request.user)
        for r in help_requests:
            r.block = safety.accept_block_reason(profile, r, indoor_ok)
            r.block_message = safety.block_message(r.block)
        context.update({
            "help_requests": help_requests,
            "area": area,
            "search": search,
            "distance_choices": geo.DISTANCE_CHOICES,
            "geo_attribution": geo.ATTRIBUTION,
            "live": _live(request, "open", area),
            "indoor_ok": indoor_ok,
            "indoor_unlock_count": safety.indoor_unlock_count(),
        })
    return render(request, "student_home.html", context)


def _student_accepted_url():
    return reverse("student_home") + "?tab=accepted"


@login_required
def student_accepted_requests(request):
    """前のURL（/home/student/accepted/）は、学生ホームの「引き受けた依頼」タブへ移す"""
    return redirect(_student_accepted_url())


@login_required
def mypage(request):
    """役割に応じたマイページへ振り分ける（役割がなければ、運営は学生証の確認へ、ほかは新規登録へ）"""
    fallback = "staff_student_ids" if request.user.is_staff else "select_role"
    return redirect(_mypage_url_name(request.user) or fallback)


def _mypage(request, model, form_class, template_name, url_name):
    """プロフィールの表示と保存（学生・高齢者で共通の処理）"""
    profile = model.objects.filter(user=request.user).first()
    if profile is None:
        # 役割が違うページを開いたときは、自分のマイページへ戻す
        return redirect("mypage")

    if request.method == "POST":
        form = form_class(request.POST, instance=profile)
        if form.is_valid():
            safety.save_profile(request.user, form)
            return redirect(url_name)
    else:
        form = form_class(instance=profile)

    context = {"profile": profile, "form": form}
    if model is StudentProfile:
        context["stats"] = _student_stats(request.user)
    return render(request, template_name, context)


@login_required
def student_mypage(request):
    profile = StudentProfile.objects.filter(user=request.user).first()
    if profile is None:
        return redirect("mypage")

    # 学生証のアップロード（プロフィールの編集とは別のフォーム）
    if request.method == "POST" and "upload_id_card" in request.POST:
        id_form = StudentIdCardForm(request.POST, request.FILES, instance=profile)
        if id_form.is_valid():
            profile = id_form.save(commit=False)
            profile.id_verified = False  # 新しい学生証は、運営がもう一度確認する
            profile.id_reject_reason = ""
            # 学生証の項目だけを保存する（利用制限などを、読み込んだときの古い値で上書きしない）
            profile.save(update_fields=["student_id_card", "id_verified", "id_reject_reason"])
            messages.success(request, "学生証を受け付けました。運営の確認が終わるまでお待ちください。")
            return redirect("student_mypage")
        profile.refresh_from_db()  # 受け付けなかったファイルを、登録済みのように表示しない
        form = StudentProfileForm(instance=profile)
    else:
        id_form = StudentIdCardForm(instance=profile)
        form = StudentProfileForm(request.POST or None, instance=profile)
        if request.method == "POST" and form.is_valid():
            if safety.save_profile(request.user, form):
                messages.warning(request, (
                    "プロフィールを保存しました。名前または大学・学年が変わったため、学生証の確認がやり直しになりました。"
                    "学生証をもう一度送ってください。運営の確認が終わるまで、新しい依頼は引き受けられません。"
                    "すでに引き受けた依頼は、そのまま続けられます。"))
            return redirect("student_mypage")
        if request.method == "POST":
            profile.refresh_from_db()  # 保存していない名前を、確認済みのように表示しない

    return render(request, "student_mypage.html", {
        "profile": profile, "form": form, "id_form": id_form,
        "stats": _student_stats(request.user),
    })


@staff_member_required
def student_id_card(request, pk):
    """運営（スタッフ）だけが学生証の画像を見られる（公開URLでは配らない）"""
    profile = get_object_or_404(StudentProfile, pk=pk)
    if not profile.student_id_card:
        raise Http404
    try:
        return FileResponse(profile.student_id_card.open("rb"))
    except FileNotFoundError:
        # データベースだけを別のPCから写したときなど、画像のファイルがない
        raise Http404("学生証のファイルが見つかりません")


def _waiting_student_ids():
    """運営の確認を待っている学生証（差し戻して再提出を待っているものは含めない）"""
    return StudentProfile.objects.exclude(student_id_card="").filter(
        id_verified=False, id_reject_reason="")


@staff_member_required
def staff_student_ids(request):
    """運営: 確認待ちの学生証の一覧"""
    profiles = list(_waiting_student_ids().select_related("user").order_by("pk"))
    for profile in profiles:
        # HEIC と PDF は画面に埋め込めないので、リンクで開いてもらう
        profile.can_preview = profile.student_id_card.name.lower().endswith((".jpg", ".jpeg", ".png"))
    return render(request, "staff_student_ids.html", {
        "profiles": profiles, "reject_form": StudentIdRejectForm(auto_id=False)})


@require_POST
@staff_member_required
def review_student_id(request, pk):
    """運営: 学生証を承認する、または理由をつけて差し戻す"""
    profile = get_object_or_404(StudentProfile, pk=pk)
    if request.POST.get("action") == "approve":
        changes = {"id_verified": True}
        done = f"{profile.name} さんの学生証を承認しました。"
    else:
        form = StudentIdRejectForm(request.POST)
        if not form.is_valid():
            messages.error(request, "差し戻す理由を選んでください。")
            return redirect("staff_student_ids")
        changes = {"id_reject_reason": form.cleaned_data["reason"]}
        done = f"{profile.name} さんの学生証を差し戻しました。"

    # 画面を開いたあとに差し替えられた画像や、ほかの運営が確認し終えたものは変更しない
    # 画面に出ていた名前・大学が変わっていたときも、学生証と見くらべ直してもらう
    updated = _waiting_student_ids().filter(
        pk=pk, student_id_card=request.POST.get("card", ""), name=request.POST.get("name", ""),
        university=request.POST.get("university", "")).update(**changes)
    if updated:
        messages.success(request, done)
    else:
        messages.error(request, "学生証が差し替えられたか、名前・大学が変わったか、すでに確認が終わっています。もう一度ご確認ください。")
    return redirect("staff_student_ids")


@login_required
def student_training(request):
    """安心講習: ルールを読んで確認クイズに全問正解すると、依頼を引き受けられるようになる"""
    if response := _student_only(request):
        return response

    profile = StudentProfile.objects.get(user=request.user)
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = ""

    wrong = []
    answers = {}
    if request.method == "POST":
        wrong = safety.grade_quiz(request.POST)
        answers = {i: request.POST.get(f"q{i}", "") for i in range(len(safety.TRAINING_QUIZ))}
        if not wrong:
            if profile.training_completed_at is None:
                profile.training_completed_at = timezone.now()
                profile.save(update_fields=["training_completed_at"])
            messages.success(request, "安心講習に合格しました。")
            return redirect(next_url or "student_home")

    quiz = [
        {
            "index": i,
            "question": q["question"],
            "choices": [(str(j), c) for j, c in enumerate(q["choices"])],
            "selected": answers.get(i, ""),
            "is_wrong": i in wrong,
        }
        for i, q in enumerate(safety.TRAINING_QUIZ)
    ]
    return render(request, "student_training.html", {
        "profile": profile,
        "rules": safety.SAFETY_RULES,
        "quiz": quiz,
        "has_wrong": bool(wrong),
        "next": next_url,
    })


@login_required
def senior_mypage(request):
    return _mypage(request, SeniorProfile, SeniorProfileForm,
                   "senior_mypage.html", "senior_mypage")


def index(request):
    return render(request, 'index.html')


# 高齢者ホーム画面を表示する関数
@login_required
def elderly_home(request):
    """高齢者ホーム: 名前で声をかけ、いま進んでいるお願いの状況を表示する"""
    if response := _senior_only(request):
        return response

    # 時間が過ぎて見つからなかった依頼は、ホームではなく一覧で知らせる
    active_requests = list(_active_requests(request.user).select_related(
        "helper__studentprofile").order_by("start_at"))
    for r in active_requests:
        if r.helper:
            r.helper_stats = _student_stats(r.helper)
    return render(request, 'elderly_home.html', {
        "profile": SeniorProfile.objects.get(user=request.user),
        "active_requests": active_requests,
        # 学生が引き受けたら、ホームの表示も自動で切り替わる
        "live": _live(request, "senior"),
    })


@login_required
@_handle_stale
def elderly_review(request, pk):
    """ありがとう送信（評価）: 来てくれた学生を星で評価する。

    評価を送ると、まだ完了になっていない依頼は完了になる（学生が完了を押し忘れても進む）。
    """
    if response := _senior_only(request):
        return response

    # 自分が出した依頼で、学生が引き受けたもの（引き受け済み・完了）だけ評価できる
    help_request = get_object_or_404(
        HelpRequest, pk=pk, requester=request.user, helper__isnull=False,
        status__in=[HelpRequest.Status.ACCEPTED, HelpRequest.Status.DONE],
    )
    helper_profile = StudentProfile.objects.filter(user=help_request.helper).first()
    review = Review.objects.filter(help_request=help_request, reviewer=request.user).first()

    if review is None and not help_request.can_thank:
        # 学生が来る前に押すと依頼が終わってしまうので、まだ送れない
        messages.info(request, safety.thank_message(help_request))
        return redirect("elderly_request_status", pk=help_request.pk)

    form = None
    if review is None:
        form = ReviewForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            review = form.save(commit=False)
            review.help_request = help_request
            review.reviewer = request.user
            if help_request.status == HelpRequest.Status.ACCEPTED:
                _saved_talk_theme(help_request)
            try:
                with transaction.atomic():
                    if (help_request.status == HelpRequest.Status.ACCEPTED
                            and not _finish_request(help_request)):
                        # 送るあいだに取り消されたなど。評価は保存しない
                        messages.info(request, "お願いの状態が変わったため、送れませんでした。もう一度ようすを見てください。")
                        return redirect("my_requests")
                    review.save()
            except IntegrityError:
                pass  # ボタンを2回押したときなど、すでに評価が保存されている
            # 送ったあとは同じ画面を開き直して「送信しました」を出す（再読み込みで二重に送らない）
            return redirect("elderly_review", pk=help_request.pk)

    return render(request, "elderly_review.html", {
        "help_request": help_request,
        "helper_profile": helper_profile,
        "review": review,
        "form": form,
    })


# 「明日」「6/1」などの言葉 → 何日後か・何月何日か
_RELATIVE_DAYS = {"今日": 0, "明日": 1, "明後日": 2, "あさって": 2}
# 「午前」などの言葉 → (何時から, 何時まで)
_TIME_RANGES = [
    ("午前", (9, 12)), ("午後", (13, 17)), ("朝", (9, 11)),
    ("昼", (12, 14)), ("夕方", (16, 18)), ("夜", (18, 20)),
]


def _schedule_from_text(desired_time, today):
    """AIがまとめた希望日時（例: 6/1（日）午前中）から、確認画面の日にちと時間の初期値を作る。

    読み取れないところは「明日の10時〜12時」にする。高齢者が確認画面で直せる。
    """
    day = today + timedelta(days=1)
    for word, days in _RELATIVE_DAYS.items():
        if word in desired_time:
            day = today + timedelta(days=days)
            break
    m = re.search(r"(\d{1,2})(?:/|月)(\d{1,2})", desired_time)
    if m:
        try:
            day = date(today.year, int(m.group(1)), int(m.group(2)))
            if day < today:
                day = day.replace(year=today.year + 1)
        except ValueError:
            pass

    start, end = time(10), time(12)
    for word, hours in _TIME_RANGES:
        if word in desired_time:
            start, end = time(hours[0]), time(hours[1])
            break
    # 「15時」「3時半」「14:30」（「2時間」の「2時」は時刻ではない）
    m = re.search(r"(\d{1,2})(?:時(?!間)(?:(半)|(\d{1,2})分)?|:(\d{2}))", desired_time)
    if m:
        hour = int(m.group(1))
        minute = 30 if m.group(2) else int(m.group(3) or m.group(4) or 0)
        morning = any(word in desired_time for word in ("午前", "朝"))
        afternoon = any(word in desired_time for word in ("午後", "夕方", "夜"))
        # 「午後3時」は15時。午前・午後がない1〜5時も、夜中ではなく昼すぎと考える
        if (afternoon and hour < 12) or (not morning and 1 <= hour <= 5):
            hour += 12
        if hour <= 21 and minute < 60:
            start, end = time(hour, minute), time(hour + 2, minute)
    return day, start, end


# AIが聞き取れなかった項目 → 確認画面に出す名前
_MISSING_LABELS = {"title": "お願いの内容", "location": "場所", "desired_time": "日時"}


# 開始までこの時間を切ってからのキャンセルを「直前キャンセル」とする
LAST_MINUTE_HOURS = 24


def _is_last_minute(help_request, now=None):
    """依頼の開始まで LAST_MINUTE_HOURS 時間以内（もう始まっている場合も含む）か"""
    return help_request.start_at - (now or timezone.now()) <= timedelta(hours=LAST_MINUTE_HOURS)


def _student_stats(user):
    """学生の信頼実績: 完了した回数・もらった星・キャンセル率・直前キャンセルの回数

    キャンセル率は「キャンセルした回数 ÷（完了した回数 ＋ キャンセルした回数）」。
    まだ終わっていない（引き受け中の）依頼は、どちらにも数えない。
    """
    done_count = HelpRequest.objects.filter(
        helper=user, status=HelpRequest.Status.DONE).count()
    # 体調不良などやむを得ない事情のキャンセルは、率にも直前キャンセルにも数えない
    cancellations = Cancellation.objects.filter(student=user, is_unavoidable=False)
    canceled_count = cancellations.count()
    resolved_count = done_count + canceled_count
    # 高齢者が送った評価（星）だけを数える
    ratings = list(Review.objects.filter(
        help_request__helper=user, reviewer=F("help_request__requester"),
    ).values_list("rating", flat=True))
    return {
        "done_count": done_count,
        "canceled_count": canceled_count,
        "resolved_count": resolved_count,
        "last_minute_count": cancellations.filter(is_last_minute=True).count(),
        "cancel_rate": round(canceled_count / resolved_count * 100) if resolved_count else None,
        "rating_count": len(ratings),
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "unavoidable_count": Cancellation.objects.filter(
            student=user, is_unavoidable=True).count(),
        "last_minute_hours": LAST_MINUTE_HOURS,
    }


def _senior_only(request):
    """高齢者でなければ自分のホームへ戻すレスポンスを返す（高齢者なら None）"""
    if _role(request.user) != "senior":
        return redirect("home")
    return None


def _student_only(request):
    """学生でなければ自分のホームへ戻すレスポンスを返す（学生なら None）"""
    if _role(request.user) != "student":
        return redirect("home")
    return None


@login_required
def create_request(request):
    """依頼作成: マイクで困りごとを話す"""
    return _senior_only(request) or render(request, "elderly_request_create.html")


@require_POST
@login_required
def confirm_request(request):
    """依頼の確認: 話した内容をAIでまとめて、高齢者に見てもらう"""
    if response := _senior_only(request):
        return response

    text = request.POST.get("text", "").strip()
    if not text:
        return render(request, "elderly_request_create.html", {
            "error": "お願いしたいことを話すか、書いてください。",
        })

    data = ai.structure_request(text)
    missing_labels = [_MISSING_LABELS[key] for key in data["missing"]]
    day, start_time, end_time = _schedule_from_text(
        data["desired_time"], timezone.localdate())
    profile = SeniorProfile.objects.get(user=request.user)
    form = HelpRequestForm(initial={
        "title": data["title"],
        "area": data["location"] or profile.area,
        "address": _last_address(request.user),
        "date": day,
        "start_time": start_time,
        "end_time": end_time,
    })
    return render(request, "elderly_request_confirm.html", {
        "form": form,
        "text": text,
        "desired_time": data["desired_time"],
        "missing_labels": missing_labels,
    })


def _last_address(user):
    """前の依頼で入れた住所（毎回入れなくてよいように、確認画面に最初から入れておく）"""
    last = HelpRequest.objects.filter(requester=user).exclude(address="").order_by(
        "-created_at").first()
    return last.address if last else ""


@require_POST
@login_required
def save_request(request):
    """確認画面で「これでお願いする」を押したら依頼を保存して、受付完了画面へ"""
    if response := _senior_only(request):
        return response

    form = HelpRequestForm(request.POST)
    if not form.is_valid():
        return render(request, "elderly_request_confirm.html", {
            "form": form,
            "text": request.POST.get("text", ""),
            "desired_time": request.POST.get("desired_time", ""),
        })

    help_request = form.save(commit=False)
    help_request.requester = request.user
    # 学生が「1km以内」などで探せるように、位置を求めておく（見つからなければ空のまま）
    point = geo.geocode(help_request.address) or geo.geocode(help_request.area)
    if point:
        help_request.latitude, help_request.longitude = point
    help_request.save()
    return redirect("request_received", pk=help_request.pk)


@login_required
def request_received(request, pk):
    """受付完了: お願いを受け付けたことを伝える（待たせずにホームへ戻ってもらう）"""
    if response := _senior_only(request):
        return response

    help_request = get_object_or_404(HelpRequest, pk=pk, requester=request.user)
    return render(request, "elderly_request_received.html", {"help_request": help_request})


# まだ終わっていない（待っている・学生が来る予定の）依頼の状態
_ACTIVE_STATUSES = [HelpRequest.Status.OPEN, HelpRequest.Status.ACCEPTED]


def _active_requests(user):
    """高齢者の待っている依頼（学生が来る予定のもの＋時間が過ぎていない募集中のもの）"""
    return HelpRequest.objects.filter(requester=user).filter(
        Q(status=HelpRequest.Status.ACCEPTED)
        | Q(status=HelpRequest.Status.OPEN, end_at__gt=timezone.now()))


@login_required
def elderly_status(request):
    """待機画面への入り口: 待っている依頼の数に応じて振り分ける

    0件 → ホーム、1件 → その依頼の待機画面、2件以上 → お願いした一覧
    """
    if response := _senior_only(request):
        return response

    active = list(_active_requests(request.user).order_by("-created_at")[:2])
    if not active:
        return redirect("elderly_home")
    if len(active) == 1:
        return redirect("elderly_request_status", pk=active[0].pk)
    return redirect("my_requests")


@login_required
def elderly_request_status(request, pk):
    """待機・マッチング: 自分が出した1件の依頼の今の様子"""
    if response := _senior_only(request):
        return response

    help_request = get_object_or_404(HelpRequest, pk=pk, requester=request.user)
    if help_request.status not in _ACTIVE_STATUSES or help_request.is_expired:
        # 終わった・取り消した・時間が過ぎた依頼は一覧で見る
        return redirect("my_requests")

    helper_profile = None
    helper_stats = None
    if help_request.helper:
        helper_profile = StudentProfile.objects.filter(user=help_request.helper).first()
        helper_stats = _student_stats(help_request.helper)
    return render(request, "elderly_status.html", {
        "demo_mode": settings.DEMO_MODE,
        "help_request": help_request,
        "helper_profile": helper_profile,
        "helper_stats": helper_stats,
        "thank_message": safety.thank_message(help_request),
        "live": _live(request, "senior"),
    })


@login_required
def cancel_request(request, pk):
    """依頼を取り消す（募集中のときと、引き受けた学生がまだ到着していないとき）

    学生が決まっているときは、確認画面で「取り消す」を押してから取り消す。
    高齢者の都合なので、学生のキャンセル率には数えない。
    """
    if response := _senior_only(request):
        return response

    help_request = get_object_or_404(HelpRequest, pk=pk, requester=request.user)
    if not help_request.can_cancel:
        messages.info(request, "学生さんが到着しているか、すでに終わっているため、取り消せませんでした。")
        return redirect("my_requests")

    helper_id = help_request.helper_id
    # 待機画面を見ているあいだに学生が決まった・変わったときは、取り消す前にもう一度たしかめる
    confirmed = helper_id is None or request.POST.get("helper") == str(helper_id)
    if request.method == "POST" and confirmed:
        # 見ていたときから状態が変わっていないときだけ取り消す
        canceled = HelpRequest.objects.filter(
            pk=pk, requester=request.user, status=help_request.status,
            helper_id=helper_id, checked_in_at__isnull=True,
        ).update(status=HelpRequest.Status.CANCELED)
        if canceled:
            messages.success(request, "お願いを取り消しました。")
        else:
            messages.info(request, "お願いの状態が変わったため、取り消せませんでした。もう一度ようすを見てください。")
        return redirect("my_requests")

    return render(request, "elderly_cancel.html", {
        "help_request": help_request,
        "helper_profile": StudentProfile.objects.filter(user=helper_id).first() if helper_id else None,
    })


@login_required
def request_again(request, pk):
    """もう一度頼む: 前に出した依頼の内容を入れた確認画面を開く（話し直さなくてよい）"""
    if response := _senior_only(request):
        return response

    old = get_object_or_404(HelpRequest, pk=pk, requester=request.user)
    # 日にちは明日にして、時間帯は前回と同じにする（確認画面で直せる）
    form = HelpRequestForm(initial={
        "title": old.title,
        "area": old.area,
        "address": old.address or _last_address(request.user),
        "location_type": old.location_type,
        "date": timezone.localdate() + timedelta(days=1),
        "start_time": timezone.localtime(old.start_at).time(),
        "end_time": timezone.localtime(old.end_at).time(),
    })
    return render(request, "elderly_request_confirm.html", {
        "form": form,
        "text": old.title,
        "desired_time": "",
        "again": True,
    })


@login_required
def my_requests(request):
    """自分の依頼一覧: 自分が出した依頼を、新しい順にすべて表示する"""
    if response := _senior_only(request):
        return response

    my_help_requests = list(HelpRequest.objects.filter(
        requester=request.user
    ).select_related("helper__studentprofile", "talk_theme").annotate(
        # 自分がもう評価を送ったか（まだなら「ありがとうを送る」ボタンを出す）
        reviewed=Exists(Review.objects.filter(
            help_request=OuterRef("pk"), reviewer=request.user)),
    ).order_by("-created_at"))
    for r in my_help_requests:
        if r.helper and r.status == HelpRequest.Status.ACCEPTED:
            r.helper_stats = _student_stats(r.helper)

    return render(request, "elderly_my_requests.html", {
        "help_requests": my_help_requests,
        "live": _live(request, "senior"),
    })


# 学生側の依頼詳細ページを表示する関数
def _requester_restricted(help_request):
    """依頼した高齢者が、違和感レポートで利用制限中か"""
    return SeniorProfile.objects.filter(
        user_id=help_request.requester_id, is_restricted=True).exists()


@login_required
def student_request_detail(request, pk):
    """依頼の詳細（学生だけ）。

    見られるのは「募集中の依頼」と「自分が引き受けた依頼」だけ。
    ほかの学生が引き受けた・終わった・取り消された依頼は、依頼した方の名前などが見えないように一覧へ戻す。
    """
    if response := _student_only(request):
        return response

    help_request = get_object_or_404(HelpRequest, pk=pk)
    is_mine = help_request.helper_id == request.user.pk
    if not is_mine and (help_request.status != HelpRequest.Status.OPEN
                        or _requester_restricted(help_request)):
        messages.info(request, "この依頼は、すでに引き受けられているか、募集が終わっています。")
        return redirect("student_home")
    requester_profile = SeniorProfile.objects.filter(user=help_request.requester).first()
    is_open = help_request.status == HelpRequest.Status.OPEN and not help_request.is_expired
    student = StudentProfile.objects.filter(user=request.user).first()
    block = safety.accept_block_reason(student, help_request) if (student and is_open) else None
    return render(request, 'student_request_detail.html', {
        "help_request": help_request,
        "requester_profile": requester_profile,
        # 引き受ける前の見本なので、AIは呼ばず決まった文章を見せる（保存済みならそれを見せる）
        "talk_theme": (help_request.talk_theme.text if hasattr(help_request, "talk_theme")
                       else _talk_theme_text(help_request, use_ai=False)),
        "is_open": is_open,
        "is_mine": is_mine,
        "can_report": safety.can_report(request.user, help_request),
        "can_accept": is_open and block is None,
        "block": block,
        "block_message": safety.block_message(block),
        # 前に来た学生から「配慮が必要」と報告された数（中身は見せない）
        "caution_count": (safety.caution_count(help_request.requester)
                          if help_request.requester_id else 0),
    })


# 学生側の活動中（トークテーマ表示）ページ
@login_required
@_handle_stale
def student_session_active(request, pk):
    """活動中: 引き受けた依頼の内容と、お話しするトークテーマを見る"""
    if response := _student_only(request):
        return response

    # 自分が引き受けた依頼だけ開ける（完了した依頼は一覧に戻す）
    help_request = get_object_or_404(
        HelpRequest, pk=pk, helper=request.user,
        status__in=[HelpRequest.Status.ACCEPTED, HelpRequest.Status.DONE],
    )
    if help_request.status == HelpRequest.Status.DONE:
        return redirect(_student_accepted_url())

    return render(request, 'student_session_active.html', {
        "support_contact": settings.SUPPORT_CONTACT,
        # 高齢者が取り消したときなどに、自動で画面を切り替える
        "live": _live(request, "student"),
        "help_request": help_request,
        "requester_profile": SeniorProfile.objects.filter(user=help_request.requester).first(),
        # 初めて開いたときにAIで作って保存し、次からは保存したものを見せる
        "talk_theme": _saved_talk_theme(help_request),
        "safety_rules": safety.SAFETY_RULES,
        # まだ押せないときの理由（押せるなら空）
        "check_in_message": safety.check_in_message(help_request),
        "completion_message": safety.completion_message(help_request),
    })


def _helper_request(request, pk):
    """自分が引き受けていて、まだ完了していない依頼"""
    return get_object_or_404(
        HelpRequest, pk=pk, helper=request.user, status=HelpRequest.Status.ACCEPTED)


@require_POST
@login_required
@_handle_stale
def check_in(request, pk):
    """安全チェック: 依頼先に着いたことを記録する（開始の60分前から）"""
    help_request = _helper_request(request, pk)
    if help_request.check_in_block:
        messages.info(request, safety.check_in_message(help_request))
        return redirect("student_session_active", pk=pk)
    # 二度押しても、最初の到着時刻を残す
    # 同時に取り消されたときは、記録しない（開き直した画面で取り消しを知らせる）
    HelpRequest.objects.filter(
        pk=help_request.pk, helper=request.user, status=HelpRequest.Status.ACCEPTED,
        checked_in_at__isnull=True).update(checked_in_at=timezone.now())
    return redirect("student_session_active", pk=pk)


@require_POST
@login_required
@_handle_stale
def check_out(request, pk):
    """安全チェック: 無事に終わって、依頼先を出たことを記録する"""
    help_request = _helper_request(request, pk)
    if help_request.checked_in_at is None:
        messages.info(request, "先に「着きました」を押してください。")
        return redirect("student_session_active", pk=pk)
    HelpRequest.objects.filter(pk=help_request.pk, checked_out_at__isnull=True).update(
        checked_out_at=timezone.now())
    return redirect("student_review", pk=pk)


# 学生側の引き受けのキャンセル
@login_required
def student_release_request(request, pk):
    """引き受けをキャンセルする: 確認画面を出し、押すと依頼を募集中に戻す

    学生は外れ、依頼は他の学生が引き受けられる。そのためチャットの履歴は消す
    （次に引き受けた学生に、前の学生とのやりとりを見せないため）。
    """
    if response := _student_only(request):
        return response

    # 自分が引き受けていて、まだ完了していない依頼だけキャンセルできる
    help_request = HelpRequest.objects.filter(
        pk=pk, helper=request.user, status=HelpRequest.Status.ACCEPTED).first()
    if help_request is None:
        messages.info(request, "この依頼は、すでにキャンセル済みか、完了しています。")
        return redirect("student_home")

    last_minute = _is_last_minute(help_request)
    if request.method == "POST":
        with transaction.atomic():
            # 同時に完了されたときは、完了のほうを優先してキャンセルしない
            released = HelpRequest.objects.filter(
                pk=pk, helper=request.user, status=HelpRequest.Status.ACCEPTED,
            ).update(status=HelpRequest.Status.OPEN, helper=None,
                     helper_released_at=timezone.now(),
                     # 次に引き受けた学生に、前の学生の到着・終了の記録を引き継がない
                     checked_in_at=None, checked_out_at=None)
            if released:
                ChatMessage.objects.filter(help_request=help_request).delete()
                # キャンセル率・直前キャンセルの回数のために、キャンセルの記録を残す
                Cancellation.objects.create(
                    student=request.user, help_request=help_request,
                    is_last_minute=last_minute,
                    is_unavoidable=request.POST.get("unavoidable") == "on")
        if released:
            messages.info(request, format_html(
                '引き受けをキャンセルしました。依頼は募集中に戻りました。'
                '気になることがあったときは、<a href="{}">運営に知らせる</a>ことができます。',
                reverse("safety_report", args=[pk])))
        else:
            messages.info(request, "この依頼は、すでにキャンセル済みか、完了しています。")
        return redirect("student_home")

    return render(request, "student_release.html", {
        "help_request": help_request,
        "is_last_minute": last_minute,
        "stats": _student_stats(request.user),
    })


@login_required
def safety_report(request, pk):
    """違和感レポート: 危険や違和感を、運営だけに知らせる（活動の完了とは別に、いつでも送れる）

    依頼の状態は変えない。報告者はログインした学生、相手は依頼した方に決まっていて、
    リクエストからは指定できない。
    """
    if response := _student_only(request):
        return response

    help_request = get_object_or_404(HelpRequest, pk=pk)
    if not safety.can_report(request.user, help_request):
        raise Http404

    report = SafetyReport.objects.filter(help_request=help_request, reporter=request.user).first()
    sent_at = report.created_at if report else None
    form = IncidentReportForm(request.POST or None, instance=report)
    if request.method == "POST" and form.is_valid():
        safety.save_report(help_request, request.user, help_request.requester,
                           form.cleaned_data["level"], form.cleaned_data["note"])
        messages.success(request, "運営に送りました。依頼した方には表示されません。")
        return redirect("safety_report", pk=pk)

    is_active = (help_request.helper_id == request.user.pk
                 and help_request.status == HelpRequest.Status.ACCEPTED)
    return render(request, "student_safety_report.html", {
        "help_request": help_request,
        "form": form,
        "sent_at": sent_at,
        "is_active": is_active,
        "support_contact": settings.SUPPORT_CONTACT,
        "back_url": (reverse("student_session_active", args=[pk]) if is_active
                     else _student_accepted_url()),
    })


# 学生から高齢者への評価（ありがとう）
@login_required
@_handle_stale
def student_thanks(request, pk):
    """完了した依頼の高齢者に、星で評価を送る（1つの依頼につき1回）"""
    if response := _student_only(request):
        return response

    help_request = get_object_or_404(
        HelpRequest, pk=pk, helper=request.user, status=HelpRequest.Status.DONE,
        requester__isnull=False,
    )
    senior_profile = SeniorProfile.objects.filter(user=help_request.requester).first()
    review = Review.objects.filter(help_request=help_request, reviewer=request.user).first()

    form = None
    if review is None:
        form = ReviewForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            review = form.save(commit=False)
            review.help_request = help_request
            review.reviewer = request.user
            try:
                with transaction.atomic():
                    review.save()
            except IntegrityError:
                pass  # ボタンを2回押したときなど、すでに評価が保存されている
            # 送ったあとは同じ画面を開き直して「送信しました」を出す（再読み込みで二重に送らない）
            return redirect("student_thanks", pk=help_request.pk)

    return render(request, "student_thanks.html", {
        "help_request": help_request,
        "senior_profile": senior_profile,
        "review": review,
        "form": form,
    })


# 学生側の完了報告（学びの記録）ページ
@login_required
@_handle_stale
def student_review(request, pk):
    """完了報告: 今日の学びを書いて送ると、依頼が完了になる（書き直しもできる）"""
    if response := _student_only(request):
        return response

    # 自分が引き受けた依頼（引き受け済み・完了）だけ報告できる
    help_request = get_object_or_404(
        HelpRequest, pk=pk, helper=request.user,
        status__in=[HelpRequest.Status.ACCEPTED, HelpRequest.Status.DONE],
    )
    if help_request.status == HelpRequest.Status.ACCEPTED and help_request.completion_block:
        return _completion_blocked(request, help_request)
    form = LearningMemoForm(request.POST or None, instance=help_request)
    # 非公開の安心チェック。「配慮が必要・危険」を報告済みなら、ここでは変えられない（専用の画面で書き直す）
    report = SafetyReport.objects.filter(help_request=help_request, reporter=request.user).first()
    reported = safety.is_concern(report)
    safety_form = None if reported else SafetyReportForm(request.POST or None, instance=report)
    if request.method == "POST" and form.is_valid() and (reported or safety_form.is_valid()):
        kept = reported
        if help_request.status == HelpRequest.Status.ACCEPTED:
            _saved_talk_theme(help_request)
        with transaction.atomic():
            if (help_request.status == HelpRequest.Status.ACCEPTED
                    and not _finish_request(help_request)):
                # 送るあいだに取り消されたなど。メモや安心チェックは保存しない（理由は移った先で伝える）
                return redirect("student_session_active", pk=pk)
            # メモだけを保存する（ほかの項目を、読み込んだときの古い値で上書きしない）
            help_request.save(update_fields=["learning_memo"])
            if help_request.checked_in_at and not help_request.checked_out_at:
                # 「無事に終わりました」を押し忘れていても、報告した時刻で終了にする
                help_request.checked_out_at = timezone.now()
                help_request.save(update_fields=["checked_out_at"])
            if help_request.requester_id and not reported:
                # 画面を開いたあとに危険の報告が送られていたら、そちらを残す（keep_concern）
                level, note = safety_form.cleaned_data["level"], safety_form.cleaned_data["note"]
                saved = safety.save_report(help_request, request.user, help_request.requester,
                                           level, note, keep_concern=True)
                kept = (saved.level, saved.note) != (level, note)
        if kept and "level" in request.POST:
            # 古い画面から安心チェックも送られてきたとき
            messages.info(request, "安心チェックは、先に運営へ送った報告のままにしました。"
                                   "変えるときは「危険や違和感を運営に知らせる」から書き直してください。")
        return redirect("student_home")

    return render(request, 'student_review.html', {
        "help_request": help_request,
        "form": form,
        "safety_form": safety_form,
        "report": report if reported else None,
    })


# ガクチカ活動証明書ページ
@login_required
def student_gakuchika(request):
    """活動証明書: 完了した依頼の数・もらった「ありがとう」・学びメモの記録"""
    if response := _student_only(request):
        return response

    records = list(HelpRequest.objects.filter(
        helper=request.user, status=HelpRequest.Status.DONE).order_by("-start_at"))
    # 高齢者が送った評価（星）だけを数える
    ratings = dict(Review.objects.filter(
        help_request__in=records, reviewer=F("help_request__requester"),
    ).values_list("help_request_id", "rating"))
    for r in records:
        rating = ratings.get(r.pk)
        r.stars = "★" * rating + "☆" * (5 - rating) if rating else ""

    average = round(sum(ratings.values()) / len(ratings), 1) if ratings else None
    profile = StudentProfile.objects.get(user=request.user)
    today = timezone.localdate()
    return render(request, 'student_gakuchika.html', {
        "profile": profile,
        "records": records,
        "done_count": len(records),
        "total_stars": sum(ratings.values()),
        "average_rating": average,
        "stats": _student_stats(request.user),
        # 証明書として見せるための情報
        "certificate_no": f"KKN-{request.user.pk:05d}-{today:%Y%m%d}",
        "issued_on": today,
        "first_on": timezone.localtime(records[-1].start_at).date() if records else None,
        "last_on": timezone.localtime(records[0].start_at).date() if records else None,
        "total_hours": _activity_hours(records),
    })


def _activity_hours(records):
    """活動時間の合計（時間、小数1けた）。

    「着きました」〜「無事に終わりました」の記録があればその時間、なければ依頼の予定の時間で数える。
    """
    total = timedelta()
    for r in records:
        if r.checked_in_at and r.checked_out_at and r.checked_out_at > r.checked_in_at:
            total += r.checked_out_at - r.checked_in_at
        else:
            total += r.end_at - r.start_at
    return round(total.total_seconds() / 3600, 1)


# 高齢者の履歴ページを表示する関数
@login_required
def elderly_history(request):
    """これまでの記録: 終わった依頼と、来てくれた学生・自分が送った評価"""
    if response := _senior_only(request):
        return response

    done_requests = HelpRequest.objects.filter(
        requester=request.user, status=HelpRequest.Status.DONE,
    ).select_related("helper__studentprofile", "talk_theme").annotate(
        # 自分が送った星の数（まだ送っていなければ None）
        my_rating=Subquery(Review.objects.filter(
            help_request=OuterRef("pk"), reviewer=request.user).values("rating")[:1]),
    ).order_by("-start_at")
    return render(request, "elderly_history.html", {"done_requests": done_requests})


# ===== チャット（依頼した高齢者と、引き受けた学生の2人だけ） =====
# 学生が引き受けると開けるようになる。完了したあとは読むだけ（書き込めない）。
# 新しいメッセージは、画面のJS（static/js/chat.js）が数秒ごとに chat_messages から取ってくる。

_CHAT_STATUSES = [HelpRequest.Status.ACCEPTED, HelpRequest.Status.DONE]


def _chat_request(request, pk):
    """チャットを開ける依頼を返す（2人以外・まだ引き受けられていない依頼は 404）"""
    help_request = get_object_or_404(HelpRequest, pk=pk, status__in=_CHAT_STATUSES)
    if request.user not in (help_request.requester, help_request.helper):
        raise Http404
    return help_request


def _chat_names(help_request):
    """チャットに出す名前（ユーザーのID → 名前）"""
    senior = SeniorProfile.objects.filter(user=help_request.requester).first()
    student = StudentProfile.objects.filter(user=help_request.helper).first()
    return {
        help_request.requester_id: senior.name if senior else "依頼した方",
        help_request.helper_id: student.name if student else "学生",
    }


def _chat_message_data(message, user, names):
    """1件のメッセージを、画面のJSに渡す形にする"""
    sent_at = timezone.localtime(message.created_at)
    return {
        "id": message.pk,
        "text": message.text,
        "mine": message.sender_id == user.pk,
        "name": names.get(message.sender_id, ""),
        "time": f"{sent_at.month}/{sent_at.day} {sent_at:%H:%M}",
    }


@login_required
@_handle_stale
def chat(request, pk):
    """チャット画面: メッセージを読む・送る"""
    help_request = _chat_request(request, pk)
    can_send = help_request.status == HelpRequest.Status.ACCEPTED
    is_student = request.user == help_request.helper

    error = ""
    if request.method == "POST":
        text = request.POST.get("text", "").strip()
        if not can_send:
            error = "この依頼は完了したので、メッセージは送れません。"
        elif not text:
            error = "メッセージを入れてください。"
        elif len(text) > 500:
            error = "メッセージは500文字までにしてください。"
        else:
            ChatMessage.objects.create(help_request=help_request, sender=request.user, text=text)
            # 送ったあとは読み込み直しても二重に送られないように、同じ画面へ移る
            return redirect("chat", pk=pk)

    names = _chat_names(help_request)
    chat_messages = [_chat_message_data(m, request.user, names)
                     for m in help_request.chat_messages.all()]
    if is_student:
        partner_name = names[help_request.requester_id]
        back_url = (reverse("student_session_active", args=[pk]) if can_send
                    else _student_accepted_url())
    else:
        partner_name = names[help_request.helper_id]
        back_url = (reverse("elderly_request_status", args=[pk]) if can_send
                    else reverse("my_requests"))

    return render(request, "chat.html", {
        "help_request": help_request,
        "chat_messages": chat_messages,
        "last_id": chat_messages[-1]["id"] if chat_messages else 0,
        "partner_name": partner_name,
        "is_student": is_student,
        "can_send": can_send,
        "back_url": back_url,
        "error": error,
        "draft": request.POST.get("text", "") if error else "",
    })


@login_required
def chat_messages(request, pk):
    """自動更新用: after より新しいメッセージだけを返す"""
    help_request = _chat_request(request, pk)
    try:
        after = int(request.GET.get("after", 0))
    except ValueError:
        after = 0
    names = _chat_names(help_request)
    new_messages = help_request.chat_messages.filter(pk__gt=after)
    return JsonResponse({
        "messages": [_chat_message_data(m, request.user, names) for m in new_messages],
        "can_send": help_request.status == HelpRequest.Status.ACCEPTED,
    })
