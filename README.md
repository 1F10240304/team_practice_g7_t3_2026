# team_practice_g7_t3_2026
チーム実習（グループ7 チーム3）「ここにいるよ」― 高齢者と学生の多世代交流マッチングアプリ

## 開発の始め方

```bash
python -m venv venv
venv\Scripts\activate            # Mac / Linux は source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env           # AI-MOP のキーを入れる（Mac / Linux は cp）
python manage.py migrate
python manage.py runserver
```

pull したあとは、`pip install -r requirements.txt` と `python manage.py migrate` をもう一度実行してください。

## テスト

```bash
python manage.py test --parallel auto
```

テスト中は AI（AI-MOP）と住所検索に通信しません。

## 授業内での使い方

このアプリは授業内だけで使うもので、一般には公開しません。発表やデモも、各自の PC の `runserver` で動かします。

- マイク（音声入力）は、自分の PC で `http://localhost:8000` または `http://127.0.0.1:8000` を開けば使えます。
- 別の端末（スマホなど）からマイクを使うときだけ HTTPS が必要です。その場合は、授業の時間内に限って
  `cloudflared tunnel --url http://127.0.0.1:8000` で一時的な URL を作り、終わったら止めてください。

## 本番公開（参考・使わない）

実際に公開するならこうする、という手順を [docs/deploy.md](docs/deploy.md) に残しています。授業では使いません。
