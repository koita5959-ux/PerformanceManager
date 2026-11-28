# PerformanceManager

開発用Linuxサーバーで動くストレステスト管理アプリ。Windowsのブラウザーから操作する。現状と今後の方針は [仕様書](_works/WebApp_PerformanceManager_Codex.md) を参照。

## 画面を開く

ブラウザーで [https://taskboard.asuscomm.com/performance-manager/](https://taskboard.asuscomm.com/performance-manager/) を開く。SSH転送を使う場合は、Windowsのエクスプローラーから **open-performance-manager.cmd** を開く。

- SSH転送を使う場合のURLは http://127.0.0.1:5201/
- 管理画面では共通パスワードを入力する。ユーザー名は不要。離席前は右上の「ログアウト」を使う。
- 最初は「専用サンプル」で「即時応答」または「遅延応答」を選び、「テスト開始」を押す。
- HTTPの並列数は最大100（実際の対象は対象設定の上限まで）。ブラウザー単独は最大2、HTTP＋ブラウザーではHTTPの指定枠に加えてブラウザー1枠を使う。
- 「CPU負荷」は専用サンプル上で計算処理を実行する。HTTPの継続負荷で並列数10を指定すると最大8プロセスで計算する。CPU使用率はハードウェアや他の処理によって変動する。停止時も開始済みの計算は完了まで続く。
- 「ストリーミング」と「HTTP＋ブラウザー」を選ぶと、HTTP応答とブラウザーの初回・最終表示を同じ実行で確認できる。
- 「継続負荷」または「段階的に増加」では、実行中に「テスト停止」が使える。
- 「履歴・比較」で2件を比較できる。実行日時を開くとCSV・JSON、操作メモが使える。
- 「サーバー監視」で開発用LinuxのCPU・メモリと取得できたコンテナ別メモリを確認できる。

## Linux側の運用

Managerはsystemdのユーザーサービス。Flask、Python 3.10以降を使用する。ブラウザー計測にはDocker内のPlaywrightとChromiumを使用する。管理画面・制御APIはTCP 5201のループバックのみ。実行結果は data/runs.sqlite3 に保存する。

    systemctl --user status performance-manager.service
    systemctl --user start performance-manager.service
    systemctl --user stop performance-manager.service
    journalctl --user -u performance-manager.service -n 80

ユーザーサービスを登録する場合は開発ユーザーで実行する。

    install -D -m 0644 deploy/performance-manager.service ~/.config/systemd/user/performance-manager.service
    systemctl --user daemon-reload
    systemctl --user enable --now performance-manager.service

共通パスワードを変更する場合は、プロジェクトルートで python3 -m manager.access を実行し、管理サービスを再起動する。パスワードのハッシュとセッション鍵は data/access.json（権限600）に保存される。変更後は再ログインが必要になる。

tb1では管理サービスがSSHログインなしでも稼働するようユーザーのlingerを有効にしている。

## Docker Collector

Docker の運用定義は `~/docker-templates/PerformanceManager/` に置き、ソースと管理側 DB は `~/services/PerformanceManager_App/` で管理する。

Collectorは独立したコンテナで、既存アプリのComposeと別に管理する。Dockerソケットと公開ポートは使わない。ホスト情報を読み取り、通常5秒間隔、負荷テスト中は1秒間隔で data/collector/ 以下へ書き出す。初回のCPU使用率は差分が揃った時点から表示する。取得元の最終時刻が45秒以上前なら欠測扱いになる。

    mkdir -p data/collector
    export PM_UID="$(id -u)" PM_GID="$(id -g)"
    docker build -t performance-manager-collector:1.4.0 collector
    docker compose -f ~/docker-templates/PerformanceManager/collector.compose.yaml up -d
    docker compose -f ~/docker-templates/PerformanceManager/collector.compose.yaml ps

監視画面の選択時刻に表示するサーバー全体のメモリ使用量は、総容量（MemTotal）から利用可能量（MemAvailable）を引いた目安。総容量の記録がない過去データでは使用量を「未取得」とし、利用可能量を表示する。

コンテナ名は Linux 側の `performance-manager-container-names.service` が Docker の一覧から取得し、Collector が採取時の名前を記録する。名前が取得できない場合や導入前の記録は「名前未取得」と表示する。Collector コンテナ自体に Docker ソケットは渡さない。名前取得サービスは Docker を操作できる権限を持つ開発ユーザーで動作する。

    install -D -m 0644 deploy/performance-manager-container-names.service ~/.config/systemd/user/performance-manager-container-names.service
    systemctl --user daemon-reload
    systemctl --user enable --now performance-manager-container-names.service

停止は同じ環境変数を設定して docker compose -f ~/docker-templates/PerformanceManager/collector.compose.yaml stop を実行する。VPSへ展開する場合はローカルで検証したイメージを移送し、採取元名、権限、保存先を現地で確認する。

## 専用サンプル以外の追加

config/targets.example.json を参考に config/targets.json を作る。アプリID、オリジン、リリース、上限、シナリオを記載する。承認済みの対象だけ approved を true にする。HTTPはGETのみ。Chromeは同一オリジンのGET・HEADを許可し、操作の対象、完了、失敗、初回表示をDOMセレクターで定義する。初期設定にはローカル専用サンプルだけを含む。

## 動作確認

開発用Linuxで python3 tests/smoke.py を実行すると、管理パスワードの入力後、Chromeでログイン、主要操作、ログアウトを確認できる。専用サンプルからの実行結果は履歴に残る。

## 現在の実装範囲

- HTTP計測はPython製Runner。k6による外部実行や固定到着率の試験は今後の項目。
- Chrome計測は操作を受け取ってから、ブラウザーが次の描画機会に完了条件を確認するまで。初回表示と最終表示を分けて記録する。
- 監視はCPU・メモリ・Swap・ロード・対応するcgroupのコンテナ別メモリを採取する。対象アプリのログ照合と外部監視取り込みは今後の項目。
- Nginxの登録情報は deploy/nginx-registration.md を参照。

## Docker Runner

管理アプリと負荷実行を分離する構成を追加した。Runner は Docker コンテナ内の API（ホストの 127.0.0.1:5202 のみ）で指示を受け、コンテナ内の一時 DB に記録した結果を管理側が取得し、管理側の SQLite に保存する。監視データも Manager の稼働中に Collector のファイルから SQLite に取り込む。管理 DB は Runner と共有しない。

初回に認証キーを作り、Docker イメージをビルドして起動する。これはローカル環境向けの手順であり、実行前に Docker の権限と利用環境を確認する。

    python3 deploy/setup-runner-token.py
    export PM_RUNNER_TOKEN="$(cat data/runner-token)"
    docker compose -f ~/docker-templates/PerformanceManager/runner.compose.yaml up -d --build
    docker compose -f ~/docker-templates/PerformanceManager/runner.compose.yaml ps

Manager に新しいコードを反映するには管理サービスの再起動が必要。Runner はホストネットワークを使うため、この Linux のループバック上の専用サンプルにも接続できる。対象の `127.0.0.1` は Runner が動くホストを指す。停止は `docker compose -f ~/docker-templates/PerformanceManager/runner.compose.yaml stop`。コンテナの再作成で Runner 内の一時データは消えるが、取得済みの結果は管理側 DB に残る。

Runner が未起動または認証キー不一致の場合、テストは開始できない。管理側が停止中の監視データは Collector の容量制限付きファイルに残る範囲のみ取得できる。Runner・Collector とも VPS への安全な通信、データ再送、環境選択、運用手順は未実装であり、このまま VPS に配置しない。Runner API の認証と Chromium の起動、専用サンプルでの HTTP・HTTP＋ブラウザーの実行と結果表示は確認済み。停止・異常終了・通信断を含む一連の受入試験は未完了。通信断時の結果再取得は未実装。

## データの保存期間

管理 DB のテスト履歴は終了時刻から14日間保持し、期限後は履歴、計測結果、メモをまとめて削除する。実行中・停止処理中のテストは削除しない。Runner の一時 DB 内の結果も同じ基準で整理する。

監視データは採取時刻から24時間保持し、グラフにも直近24時間を表示する。管理 DB と Collector の採取ファイルは、それぞれ起動時と約1分ごとに期限切れを整理する。古い採取ファイルからの再登録も行わない。停止中は整理されず、再起動後に行う。SQLite は削除領域を再利用するが、ファイルサイズが直ちに小さくなるとは限らない。バックアップと公開用コピーは自動削除の対象外。

さくら VPS からの監視データ転送・保持期間の制御は未実装。

## Git と Docker 定義の管理

Git リポジトリはこの管理ディレクトリーに置き、VPS に Git の履歴や開発用ファイルを配備しない。`data/` の運用 DB・認証情報、実際の対象設定とローカル環境の設定は Git に含めない。AI との相談用に、実データを含む DB のコピー `docs/reference.sqlite3` を公開する。VPS 向けの配備方法や軽量化は、VPS 導入時に別途検討する。

Docker Compose の原本は `deploy/compose/` で Git 管理し、実際の運用には `~/docker-templates/PerformanceManager/` の同名ファイルを使用する。原本を変更したら運用側との差分を確認し、適用前に運用側に独自の変更がないか確認する。

    diff -u deploy/compose/runner.compose.yaml ~/docker-templates/PerformanceManager/runner.compose.yaml
    diff -u deploy/compose/collector.compose.yaml ~/docker-templates/PerformanceManager/collector.compose.yaml

適用する場合は、必要に応じて運用側のファイルをバックアップしてから原本をコピーし、Compose の設定検証後に対象コンテナを更新する。原本内の相対パスは運用先を基準としており、運用先の Compose ファイルから実行する。

### 変更の記録と GitHub への送信

公開前の確認だけを行う場合：

    python3 scripts/publish.py --check

変更を確認して記録・送信する場合：

    python3 scripts/publish.py -m "変更内容を短く記入"

スクリプトは一時 DB から構造を生成し、運用 DB を読み取り専用でコピーして `docs/reference.sqlite3` を更新する。コピーには実際のテスト履歴・メモ・監視値・コンテナ名が含まれ、認証試行履歴は除外する。既知の認証文字列・認証に関する JSON 項目や未知のテーブルを検出した場合は公開を中止するが、検出はすべての秘密情報を保証するものではない。公開前に内容を確認する。DB を更新せずソースだけ送る場合は `--without-db` を付ける。

公開 DB はスナップショットであり、運用 DB の更新がリアルタイムで反映されるものではない。次回のスクリプト実行時に更新される。Git の履歴に残った過去の実データは、運用 DB で期限後に整理しても自動的には消えない。

Docker 定義の原本と運用先の差、Git の変更と公開先を表示し、確認後にコミットして Push する。未追跡ファイルの中身は自動表示されないため、公開に適した内容か事前に確認する。Docker 定義に差があれば、内容を確認して解消するまで送信しない。送信に失敗しても作成済みのコミットはローカルに残り、再実行できる。
