# 本番公開の手順（VPS ＋ Gunicorn ＋ PostgreSQL ＋ Cloudflare Tunnel）

> **このアプリは授業内だけで使うもので、一般には公開しません。**
> この手順書は「実際に公開するならこうする」という参考として残しているもので、実行する予定はありません。
> 授業内では、各自の PC で `python manage.py runserver` を使って動かします（README を参照）。

マイク（音声入力）は HTTPS でないと使えないため、発表のデモは本番環境で行います。
ここでは Ubuntu の VPS を例にします。`kokoniiruyo.example.com` は自分のドメインに置きかえてください。

## 0. 必要なもの

- Ubuntu 24.04 などの VPS（月500〜1,000円程度）
- Cloudflare に登録したドメイン（Quick Tunnel で一時的な URL を使うなら不要）
- AI-MOP の API キー

## 1. サーバーの準備

```bash
sudo apt update
sudo apt install -y python3 python3-venv git postgresql
```

## 2. PostgreSQL の準備

```bash
sudo -u postgres psql
```

```sql
CREATE USER kokoniiruyo WITH PASSWORD '強いパスワード';
CREATE DATABASE kokoniiruyo OWNER kokoniiruyo;
\q
```

## 3. アプリを置く

```bash
sudo mkdir -p /srv/kokoniiruyo && sudo chown $USER /srv/kokoniiruyo
git clone https://github.com/1F10240304/team_practice_g7_t3_2026.git /srv/kokoniiruyo
cd /srv/kokoniiruyo
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env
```

`.env` を開いて、本番用の行のコメント（`#`）を外して値を入れます。

```ini
AI_MOP_BASE_URL=...
AI_MOP_API_KEY=...
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=（下のコマンドで作った値）
DJANGO_ALLOWED_HOSTS=kokoniiruyo.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://kokoniiruyo.example.com
POSTGRES_DB=kokoniiruyo
POSTGRES_USER=kokoniiruyo
POSTGRES_PASSWORD=強いパスワード
```

```bash
venv/bin/python -c "import secrets; print(secrets.token_urlsafe(50))"   # SECRET_KEY を作る
chmod 600 .env                                  # 自分以外が読めないようにする
venv/bin/python manage.py check --deploy        # 設定の確認（問題がなければ "no issues"）
venv/bin/python manage.py migrate
venv/bin/python manage.py collectstatic --noinput
venv/bin/python manage.py createsuperuser       # 運営（学生証の確認など）用
```

## 4. Gunicorn を常に動かす（systemd）

`/etc/systemd/system/kokoniiruyo.service`

```ini
[Unit]
Description=kokoniiruyo (Django)
After=network.target postgresql.service

[Service]
User=ubuntu
WorkingDirectory=/srv/kokoniiruyo
ExecStart=/srv/kokoniiruyo/venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 2 --timeout 60
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kokoniiruyo
curl -I http://127.0.0.1:8000/ -H "Host: kokoniiruyo.example.com" -H "X-Forwarded-Proto: https"   # 200 か 302 が返ればOK
```

`--timeout 60` は、AI の応答待ち（最大15秒）で Gunicorn が止められないようにするためです。

## 5. Cloudflare Tunnel で HTTPS 公開

[cloudflared をインストール](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) してから:

```bash
cloudflared tunnel login
cloudflared tunnel create kokoniiruyo
cloudflared tunnel route dns kokoniiruyo kokoniiruyo.example.com
```

`~/.cloudflared/config.yml`

```yaml
tunnel: kokoniiruyo
credentials-file: /home/ubuntu/.cloudflared/<トンネルID>.json
ingress:
  - hostname: kokoniiruyo.example.com
    service: http://127.0.0.1:8000
  - service: http_status:404
```

```bash
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```

`https://kokoniiruyo.example.com` を開き、マイクが使えることを確認します。

### ドメインがない場合（一時的な URL）

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

表示された `https://xxxx.trycloudflare.com` を `.env` の `DJANGO_ALLOWED_HOSTS` と
`DJANGO_CSRF_TRUSTED_ORIGINS` に書いて、`sudo systemctl restart kokoniiruyo` します。
URL は起動するたびに変わるので、発表当日は固定のドメインを使うのがおすすめです。

## 6. 更新するとき

```bash
cd /srv/kokoniiruyo
git pull
venv/bin/pip install -r requirements.txt
venv/bin/python manage.py migrate
venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart kokoniiruyo
```

## 7. バックアップ

```bash
pg_dump -U kokoniiruyo kokoniiruyo > backup_$(date +%Y%m%d).sql
```

学生証の画像は `/srv/kokoniiruyo/media/` にあります。個人情報なので、公開されない場所に保管してください。

## 外部に送るデータについて

- **AI-MOP**: 高齢者が話した内容（依頼の文章）と、依頼のタイトル（トークテーマ作成）。
- **国土地理院の住所検索**: 依頼の住所の**町名まで**（例：東京都北区赤羽台一丁目）。番地・建物名は送りません。
  学生が場所を入れて探すときも、同じく町名までにしてから送ります。

### 国土地理院の住所検索の使い方（地理院地図の利用規約に沿って使う）

住所検索は申請・APIキーなしで使えますが、公式に案内された API ではないため、次の決まりで使います
（`team_project/geo.py` の先頭にも同じことを書いています）。

| 決まり | このアプリでの対応 |
|---|---|
| サーバーに負荷をかけない | 通信は「依頼を保存するとき」「学生が場所を入れて探すとき」の1回ずつだけ。同じ地名は覚えて使い回す。まとめて大量に送る処理は作らない |
| 出典を書く | 学生ホームの距離の近くに「出典：国土地理院」を表示 |
| 予告なく止まる・変わることがある | 失敗しても依頼の保存・一覧・地域名での絞り込みは使える（距離が「距離不明」になるだけ） |
| 個人情報を送らない（このアプリの決まり） | 町名までに切り詰めてから送る。高齢者の確認画面にもそのことを表示 |

町名までしか使わないので、距離は数百mずれることがあります。画面では 0.5km 単位の「目安」で表示します。

発表当日などに住所検索が止まっていたら、`.env` に `GEOCODING_ENABLED=0` を書いて
`sudo systemctl restart kokoniiruyo` すれば、距離の機能だけを外して動かせます。
