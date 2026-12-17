from django.contrib import admin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.text import Truncator

from .models import ChatMessage, HelpRequest, Review, SafetyReport, SeniorProfile, StudentProfile


class SafetyCheckFilter(admin.SimpleListFilter):
    """到着したのに、終わりの時間を過ぎても「無事に終わりました」が押されていない依頼"""
    title = "安全チェック"
    parameter_name = "safety"

    def lookups(self, request, model_admin):
        return [("needs_check", "要確認（終了の連絡がない）")]

    def queryset(self, request, queryset):
        if self.value() == "needs_check":
            return queryset.filter(checked_in_at__isnull=False, checked_out_at__isnull=True,
                                   end_at__lte=timezone.now())
        return queryset


@admin.register(HelpRequest)
class HelpRequestAdmin(admin.ModelAdmin):
    # 一覧で依頼の内容と状態がひと目で分かるようにする
    list_display = ["title", "area", "location_type", "start_at", "end_at", "status",
                    "checked_in_at", "checked_out_at", "needs_safety_check", "created_at"]
    # 状態（募集中・引き受け済み・完了）で絞り込めるようにする
    list_filter = ["status", "location_type", SafetyCheckFilter]
    # 依頼内容と地域で検索できるようにする
    search_fields = ["title", "area"]
    # 新しい依頼が上に来るようにする
    ordering = ["-created_at"]

    @admin.display(boolean=True, description="要確認")
    def needs_safety_check(self, obj):
        return obj.needs_safety_check


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "university", "user", "training_completed_at", "id_card_link",
                    "id_verified", "is_restricted"]
    list_filter = ["id_verified", "is_restricted"]
    actions = ["verify_id", "lift_restriction"]

    @admin.display(description="学生証")
    def id_card_link(self, obj):
        if not obj.student_id_card:
            return "未登録"
        return format_html('<a href="{}" target="_blank">見る</a>',
                           reverse("student_id_card", args=[obj.pk]))

    @admin.action(description="学生証を確認済みにする")
    def verify_id(self, request, queryset):
        queryset.exclude(student_id_card="").update(id_verified=True, id_reject_reason="")

    @admin.action(description="利用制限を解除する")
    def lift_restriction(self, request, queryset):
        queryset.update(is_restricted=False)


@admin.register(SeniorProfile)
class SeniorProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "area", "user", "is_restricted"]
    list_filter = ["is_restricted"]
    actions = ["lift_restriction"]

    @admin.action(description="利用制限を解除する")
    def lift_restriction(self, request, queryset):
        queryset.update(is_restricted=False)


@admin.register(SafetyReport)
class SafetyReportAdmin(admin.ModelAdmin):
    """非公開の安心チェック（運営だけが見る）"""
    # 活動の前やキャンセルのあとにも届くので、依頼の今の状態も並べる
    list_display = ["help_request__title", "help_request__status", "reporter", "target", "level",
                    "short_note", "created_at"]
    list_filter = ["level"]
    list_select_related = ["help_request", "reporter", "target"]
    search_fields = ["note", "help_request__title"]
    ordering = ["-created_at"]

    @admin.display(description="気になったこと")
    def short_note(self, obj):
        return Truncator(obj.note).chars(40)


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ["help_request", "reviewer", "rating", "created_at"]
    list_filter = ["rating"]


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ["help_request", "sender", "text", "created_at"]
