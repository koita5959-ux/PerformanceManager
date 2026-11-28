# Nginx登録情報

| 項目 | 内容 |
|---|---|
| サービス | PerformanceManager 管理画面・制御API |
| Linuxホスト | tb1（192.168.0.123） |
| 公開URL | https://taskboard.asuscomm.com/performance-manager/ |
| 上流 | http://127.0.0.1:5201/performance-manager/ |
| 設定 | /etc/nginx/sites-available/default のHTTPSサーバーブロックから /etc/nginx/snippets/performance-manager.conf を読み込む |
| 設定の原本 | deploy/nginx-performance-manager.conf |
| 変更前バックアップ | /var/backups/nginx/default-before-performance-manager-n_nymgax |
| ポート台帳 | /home/adminterml1/ports.md |

公開URLは共通パスワードでログインする。HTTPSセッションCookieの適用範囲は /performance-manager/。ログイン試行は公開URL全体で15分間に5回、24時間に20回まで。成功した試行は回数から除外し、試行履歴はSQLiteに保存する。SSH転送からの管理画面は別の試行枠を使う。

2026-11-28にNginxの構文検証と設定再読み込み、Windowsからの公開URL到達、公開URL経由のログイン・混合テスト・CSV・ログアウトを確認した。既存ルートとDesignWorkのHTTP応答も変更前後で照合した。

公開を停止する場合は、HTTPSサーバーブロックから上記snippetの include 行を外し、sudo nginx -t が成功してから sudo systemctl reload nginx を実行する。
