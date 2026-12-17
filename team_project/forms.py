from datetime import datetime

from django import forms
from django.utils import timezone

from .models import HelpRequest, Review, SafetyReport, SeniorProfile, StudentProfile


class StudentProfileForm(forms.ModelForm):
    class Meta:
        model = StudentProfile
        fields = ["name", "university", "introduction", "skills"]


class SeniorProfileForm(forms.ModelForm):
    class Meta:
        model = SeniorProfile
        fields = ["name", "area", "introduction", "needs", "family_email"]
        help_texts = {
            "family_email": "お願いが終わったら、来てくれた学生さんの名前と時間をここへお知らせします",
        }


class StudentSignupForm(forms.ModelForm):
    """学生の新規登録で入力するプロフィール項目"""
    class Meta:
        model = StudentProfile
        fields = ["name", "university"]


class SeniorSignupForm(forms.ModelForm):
    """高齢者の新規登録で入力するプロフィール項目"""
    class Meta:
        model = SeniorProfile
        fields = ["name", "area"]


class HelpRequestForm(forms.ModelForm):
    """高齢者が確認画面で見直す依頼の内容（日にちと時間は別々に入力する）"""
    date = forms.DateField(label="日にち", widget=forms.DateInput(attrs={"type": "date"}))
    start_time = forms.TimeField(label="何時から", widget=forms.TimeInput(
        attrs={"type": "time"}, format="%H:%M"))
    end_time = forms.TimeField(label="何時まで", widget=forms.TimeInput(
        attrs={"type": "time"}, format="%H:%M"))

    # 新しく依頼するときは、住所を必ず入れてもらう
    address = forms.CharField(
        label="住所", max_length=200,
        help_text="引き受けた学生さんにだけ表示されます",
        widget=forms.TextInput(attrs={"placeholder": "例: 東京都北区赤羽台1-2-3 ○○マンション101"}),
        error_messages={"required": "住所を入れてください。"},
    )

    class Meta:
        model = HelpRequest
        fields = ["title", "area", "address", "location_type"]
        labels = {"title": "お願いすること", "area": "場所", "location_type": "学生さんに来てほしい場所"}
        widgets = {"location_type": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 選ばなかったときは、安全側の「家の中」にする
        self.fields["location_type"].required = False

    def clean_location_type(self):
        return self.cleaned_data.get("location_type") or HelpRequest.LocationType.INDOOR

    def clean(self):
        cleaned_data = super().clean()
        start_time = cleaned_data.get("start_time")
        end_time = cleaned_data.get("end_time")
        if start_time and end_time and end_time <= start_time:
            self.add_error("end_time", "終わりの時間は、始まりの時間より後にしてください。")
        # AIが日にちを読み間違えたときなどに、過ぎた日時で依頼が出ないようにする
        date = cleaned_data.get("date")
        if date and start_time:
            start_at = timezone.make_aware(datetime.combine(date, start_time))
            if start_at <= timezone.now():
                self.add_error("date", "過ぎた日時になっています。日にちと時間を見直してください。")
        return cleaned_data

    def save(self, commit=True):
        help_request = super().save(commit=False)
        date = self.cleaned_data["date"]
        help_request.start_at = timezone.make_aware(
            datetime.combine(date, self.cleaned_data["start_time"]))
        help_request.end_at = timezone.make_aware(
            datetime.combine(date, self.cleaned_data["end_time"]))
        if commit:
            help_request.save()
        return help_request


class LearningMemoForm(forms.ModelForm):
    """学生の完了報告（今日教わったこと・気づき。つらい活動だった日などは、書かなくてもよい）"""
    class Meta:
        model = HelpRequest
        fields = ["learning_memo"]


class ReviewForm(forms.ModelForm):
    """依頼が終わったあとの評価（星1〜5と、なくてもよいひとこと）"""
    class Meta:
        model = Review
        fields = ["rating", "comment"]
        widgets = {"rating": forms.HiddenInput()}  # 星は画面のボタンで選ぶ
        error_messages = {
            "rating": {"required": "星をタップして評価を選んでください。"},
        }


class SafetyReportForm(forms.ModelForm):
    """学生の完了報告に付ける、非公開の安心チェック（依頼した方には表示されない）"""
    class Meta:
        model = SafetyReport
        fields = ["level", "note"]
        widgets = {
            "level": forms.RadioSelect,
            "note": forms.Textarea(attrs={"rows": 3}),
        }
        error_messages = {
            "level": {"required": "安心チェックを選んでください。"},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 「---------」のような空の選択肢を消す（最初は何も選ばれていない状態にする）
        self.fields["level"].choices = [
            c for c in self.fields["level"].choices if c[0] != ""]

    def clean(self):
        cleaned_data = super().clean()
        level = cleaned_data.get("level")
        if level and level != SafetyReport.Level.SAFE and not cleaned_data.get("note", "").strip():
            self.add_error("note", "どんなことがあったか、ひとこと書いてください。")
        return cleaned_data


class IncidentReportForm(SafetyReportForm):
    """活動の完了とは別に送る違和感レポート（気になることがあるときに使うので「問題なし」はない）"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["level"].choices = [
            c for c in self.fields["level"].choices if c[0] != SafetyReport.Level.SAFE]


# 学生証として受け付けるファイル
_ID_CARD_EXTENSIONS = (".jpg", ".jpeg", ".png", ".heic", ".pdf")
_ID_CARD_MAX_BYTES = 5 * 1024 * 1024


class StudentIdRejectForm(forms.Form):
    """学生証の差し戻し（運営が選んだ理由を、そのまま学生に見せる）"""
    REASONS = [
        "写真がぼやけていて、文字が読めませんでした。",
        "学生証の一部が写っていませんでした。",
        "登録された名前・大学と、学生証の内容が違っていました。",
        "学生証の有効期限が切れていました。",
        "学生証ではない画像でした。",
    ]
    reason = forms.ChoiceField(
        label="差し戻す理由", choices=[("", "理由を選ぶ")] + [(r, r) for r in REASONS],
        error_messages={"required": "差し戻す理由を選んでください。"})


class StudentIdCardForm(forms.ModelForm):
    """学生証の登録（運営が目で確認してから、依頼を引き受けられるようになる）"""
    class Meta:
        model = StudentProfile
        fields = ["student_id_card"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student_id_card"].required = True
        self.fields["student_id_card"].widget.attrs["accept"] = "image/*,.pdf"

    def clean_student_id_card(self):
        f = self.cleaned_data["student_id_card"]
        if not f.name.lower().endswith(_ID_CARD_EXTENSIONS):
            raise forms.ValidationError("写真（JPG・PNG・HEIC）か PDF を選んでください。")
        if f.size > _ID_CARD_MAX_BYTES:
            raise forms.ValidationError("ファイルが大きすぎます（5MBまで）。")
        return f
