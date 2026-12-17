from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),

    # ===== 新規登録・ホーム・マイページ（役割に応じて振り分ける） =====
    path("signup/", views.select_role, name="select_role"),
    path("signup/student/", views.student_signup, name="student_signup"),
    path("signup/senior/", views.senior_signup, name="senior_signup"),
    path("home/", views.home, name="home"),
    path("mypage/", views.mypage, name="mypage"),

    # ===== 学生 =====
    path("home/student/", views.student_home, name="student_home"),
    path("home/student/accepted/", views.student_accepted_requests,
         name="student_accepted_requests"),  # 前のURL（学生ホームの「引き受けた依頼」タブへ移す）
    path("mypage/student/", views.student_mypage, name="student_mypage"),
    path("mypage/student/gakuchika/", views.student_gakuchika, name="student_gakuchika"),
    path("training/", views.student_training, name="student_training"),  # 安心講習
    # 依頼を探す → 詳細 → 引き受ける → 活動中 → 到着・終了 → 完了報告 → 高齢者への評価
    path("requests/", views.request_list, name="request_list"),  # 前のURL（学生ホームへ移す）
    path("requests/<int:pk>/detail/", views.student_request_detail, name="student_request_detail"),
    path("requests/<int:pk>/accept/", views.accept_request, name="accept_request"),
    path("requests/<int:pk>/active/", views.student_session_active, name="student_session_active"),
    path("requests/<int:pk>/check-in/", views.check_in, name="check_in"),
    path("requests/<int:pk>/check-out/", views.check_out, name="check_out"),
    path("requests/<int:pk>/complete/", views.complete_request, name="complete_request"),
    path("requests/<int:pk>/report/", views.student_review, name="student_review"),
    path("requests/<int:pk>/safety-report/", views.safety_report, name="safety_report"),  # いつでも送れる
    path("requests/<int:pk>/thanks/", views.student_thanks, name="student_thanks"),
    path("requests/<int:pk>/release/", views.student_release_request, name="student_release_request"),

    # ===== 高齢者 =====
    path('elderly-home/', views.elderly_home, name='elderly_home'),
    path("mypage/senior/", views.senior_mypage, name="senior_mypage"),
    # 依頼の流れ: 依頼作成（マイク） → 確認 → 保存 → 受付完了
    path('create-request/', views.create_request, name='create_request'),
    path('create-request/confirm/', views.confirm_request, name='confirm_request'),
    path('create-request/save/', views.save_request, name='save_request'),
    path('create-request/<int:pk>/received/', views.request_received, name='request_received'),
    # 依頼の様子・取り消し・もう一度頼む・一覧・評価・これまでの記録
    path('elderly-status/', views.elderly_status, name='elderly_status'),
    path('elderly-status/<int:pk>/', views.elderly_request_status, name='elderly_request_status'),
    path('elderly-requests/', views.my_requests, name='my_requests'),
    path('elderly-requests/<int:pk>/cancel/', views.cancel_request, name='cancel_request'),
    path('elderly-requests/<int:pk>/again/', views.request_again, name='request_again'),
    path('elderly-review/<int:pk>/', views.elderly_review, name='elderly_review'),
    path('elderly-history/', views.elderly_history, name='elderly_history'),

    # ===== 共通 =====
    # チャット（依頼した高齢者と、引き受けた学生の2人だけ）
    path("requests/<int:pk>/chat/", views.chat, name="chat"),
    path("requests/<int:pk>/chat/messages/", views.chat_messages, name="chat_messages"),
    # 自動更新（画面のJSが数秒ごとに確認する）
    path("live/<str:kind>/", views.live_version, name="live_version"),

    # ===== 運営 =====
    path("staff/student-ids/", views.staff_student_ids, name="staff_student_ids"),  # 学生証の確認
    path("staff/student-ids/<int:pk>/review/", views.review_student_id, name="review_student_id"),
    path("staff/student-id/<int:pk>/", views.student_id_card, name="student_id_card"),  # 学生証の画像
]
