from django import forms
from django.contrib import admin
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.text import Truncator

from . import safety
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


class StudentProfileAdminForm(forms.ModelForm):
    def clean_id_verified(self):
        """承認は「学生証の確認」の画面だけで行う（ここでは取り消しだけできる）

        開いたままの古い編集画面を保存して、取り消された承認が元に戻るのを防ぐ。
        """
        verified = self.cleaned_data["id_verified"]
        if verified and self.instance.pk and not self.instance.id_verified:
            raise forms.ValidationError(
                "承認は「学生証の確認」の画面で行ってください。この画面を開いたあとに確認がやり直しになった場合は、開き直してください。")
        return verified


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "university", "user", "training_completed_at", "id_card_link",
                    "id_verified", "is_restricted"]
    list_filter = ["id_verified", "is_restricted"]
    actions = ["open_id_review", "lift_restriction"]
    form = StudentProfileAdminForm
    readonly_fields = ["id_reject_reason"]

    def save_model(self, request, obj, form, change):
        """変えた項目だけを保存する。名前・大学を変えたら、マイページと同じように学生証の確認をやり直す"""
        if not change:
            return super().save_model(request, obj, form, change)
        safety.lock_profile(form.initial["user"])
        recheck = safety.id_recheck_changes(obj)
        for name, value in recheck.items():
            setattr(obj, name, value)
        obj.save(update_fields={*form.changed_data, *recheck})

    @admin.display(description="学生証")
    def id_card_link(self, obj):
        if not obj.student_id_card:
            return "未登録"
        return format_html('<a href="{}" target="_blank">見る</a>',
                           reverse("student_id_card", args=[obj.pk]))

    @admin.action(description="学生証を確認する（確認の画面を開く）")
    def open_id_review(self, request, queryset):
        # 一覧からまとめて承認すると、表示したあとに変わった名前や学生証まで承認してしまう
        return redirect("staff_student_ids")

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
