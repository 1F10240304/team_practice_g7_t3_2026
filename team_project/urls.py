from django.urls import path
from . import views

urlpatterns = [
    # 依頼
    path("requests/", views.request_list, name="request_list"),
    path("requests/<int:pk>/accept/", views.accept_request, name="accept_request"),
    path("requests/<int:pk>/complete/", views.complete_request, name="complete_request"),
    # チャット（依頼した高齢者と、引き受けた学生の2人だけ）
    path("requests/<int:pk>/chat/", views.chat, name="chat"),
    path("requests/<int:pk>/chat/messages/", views.chat_messages, name="chat_messages"),
    # 自動更新（画面のJSが数秒ごとに確認する）
    path("live/<str:kind>/", views.live_version, name="live_version"),
    # 新規登録
    path("signup/", views.select_role, name="select_role"),
    path("signup/student/", views.student_signup, name="student_signup"),
    path("signup/senior/", views.senior_signup, name="senior_signup"),
    # ホーム
    path("home/", views.home, name="home"),
    path("home/student/", views.student_home, name="student_home"),
    path("home/student/accepted/", views.student_accepted_requests,
         name="student_accepted_requests"),
    # マイページ
    path("mypage/", views.mypage, name="mypage"),
    path("mypage/student/", views.student_mypage, name="student_mypage"),
    path("mypage/senior/", views.senior_mypage, name="senior_mypage"),
    path('', views.index, name='index'),
    path('elderly-home/', views.elderly_home, name='elderly_home'),
    # 高齢者の依頼の流れ: 依頼作成（マイク） → 確認 → 保存 → 待機
    path('create-request/', views.create_request, name='create_request'),
    path('create-request/confirm/', views.confirm_request, name='confirm_request'),
    path('create-request/save/', views.save_request, name='save_request'),
    path('create-request/<int:pk>/received/', views.request_received, name='request_received'),
    path('elderly-status/', views.elderly_status, name='elderly_status'),
    path('elderly-status/<int:pk>/', views.elderly_request_status, name='elderly_request_status'),
    path('elderly-requests/<int:pk>/cancel/', views.cancel_request, name='cancel_request'),
    path('elderly-requests/<int:pk>/again/', views.request_again, name='request_again'),
    path('elderly-requests/', views.my_requests, name='my_requests'), 
    path('elderly-review/<int:pk>/', views.elderly_review, name='elderly_review'),
    # requests/ の下あたりに追加してください
    path("requests/<int:pk>/detail/", views.student_request_detail, name="student_request_detail"),
    # requests/ の下あたりに追加してください
    path("requests/<int:pk>/active/", views.student_session_active, name="student_session_active"),
    path("requests/<int:pk>/report/", views.student_review, name="student_review"),
    path("requests/<int:pk>/release/", views.student_release_request, name="student_release_request"),
    path("requests/<int:pk>/thanks/", views.student_thanks, name="student_thanks"),
    # 安全チェック（到着・終了）
    path("requests/<int:pk>/check-in/", views.check_in, name="check_in"),
    path("requests/<int:pk>/check-out/", views.check_out, name="check_out"),
    # 安心講習（ルールの確認クイズ）
    path("training/", views.student_training, name="student_training"),
    # 学生証の確認（運営だけが見られる）
    path("staff/student-ids/", views.staff_student_ids, name="staff_student_ids"),
    path("staff/student-ids/<int:pk>/review/", views.review_student_id, name="review_student_id"),
    # 学生証の画像（運営だけが見られる）
    path("staff/student-id/<int:pk>/", views.student_id_card, name="student_id_card"),
    # 学生マイページの下あたりに追加
    path("mypage/student/gakuchika/", views.student_gakuchika, name="student_gakuchika"),
    # 高齢者ホームの下あたりに追加
    path('elderly-history/', views.elderly_history, name='elderly_history'),
]

