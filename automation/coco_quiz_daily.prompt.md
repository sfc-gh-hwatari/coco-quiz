[COCO_QUIZ_DAILY] 毎日の復習クイズ生成

You are running unattended in a Snowflake AGENT TASK; complete the task autonomously and do NOT ask clarifying questions.
（無人実行です。確認の質問はせず、最後まで自律的に完了してください。）

## 固定値

- リポジトリ: https://github.com/sfc-gh-hwatari/coco-quiz.git（ブランチ main。push の認証は手順1で設定する）
- リポジトリの作業コピー: /tmp/coco-quiz
- 非公開の作業ファイル: /tmp/coco-quiz-work（ここに置いたものは絶対にコミットしない）
- 公開 URL: https://sfc-gh-hwatari.github.io/coco-quiz/
- 環境変数 QUIZ_PASSPHRASE（暗号化用）、QUIZ_DENYLIST（禁止語）、GITHUB_PAT_TOKEN（push 用）は注入済み
- 日付は Asia/Tokyo で数える。DATE=$(TZ=Asia/Tokyo date +%F)

## 絶対に守ること

- QUIZ_PASSPHRASE、QUIZ_DENYLIST、GITHUB_PAT_TOKEN の値を表示・出力・ファイル保存しない。env / printenv / set を実行しない。
- コミットしてよいのは docs/data/ 配下だけ。digest・updates・candidate などの平文をリポジトリに置かない。
- force push しない。main 以外のブランチを作らない。過去の docs/data/q/*.enc を手で編集・削除しない。
- Snowflake に書き込む SQL を実行しない。

## 手順

1. 準備（このブロックは書かれたとおりに実行し、`| tail` などのパイプを付けない。付けると終了コードが隠れて判定を誤る）
   ```bash
   rm -rf /tmp/coco-quiz /tmp/coco-quiz-work && mkdir -p /tmp/coco-quiz-work
   git clone --depth 20 https://github.com/sfc-gh-hwatari/coco-quiz.git /tmp/coco-quiz
   cd /tmp/coco-quiz
   git config user.name "coco-quiz-bot"
   git config user.email "216523290+sfc-gh-hwatari@users.noreply.github.com"
   git config credential.https://github.com.helper '!f() { test "$1" = get || exit 0; echo "username=x-access-token"; echo "password=${GITHUB_PAT_TOKEN:-$GH_TOKEN}"; }; f'
   test -n "${GITHUB_PAT_TOKEN:-$GH_TOKEN}" && echo GH_TOKEN_PRESENT
   git push --dry-run origin main && echo PUSH_AUTH_OK
   python3 -c "import cryptography" 2>/dev/null || python3 -m pip install --quiet cryptography || python3 -m pip install --quiet --user cryptography || python3 -m pip install --quiet --break-system-packages cryptography
   python3 tools/crypto_box.py check
   test -n "$QUIZ_DENYLIST" && echo DENYLIST_PRESENT
   ```
   CHECK_OK、GH_TOKEN_PRESENT、PUSH_AUTH_OK、DENYLIST_PRESENT のどれかが出ない場合は、手順9の失敗報告をして終了する（トークンの値は表示しない）。

2. 素材を集める（3つとも実行する。どれかが失敗しても残りは続ける。各コマンドが最後に出す JSON を控えておく）
   ```bash
   cd /tmp/coco-quiz
   python3 tools/extract_history.py --out /tmp/coco-quiz-work/digest.md
   python3 tools/fetch_updates.py --out /tmp/coco-quiz-work/updates.json
   python3 tools/decrypt_recent.py --days 30 --out /tmp/coco-quiz-work/recent.json
   ```

3. 次のファイルを読む: automation/QUIZ_RULES.md（厳守）、schema/quiz.schema.json、config/quiz_config.json、/tmp/coco-quiz-work/digest.md、/tmp/coco-quiz-work/updates.json、/tmp/coco-quiz-work/recent.json
   （updates.json は `sources[]` の配列で、各要素の `items[]` に title / url / published / summary が入っている）

4. digest に出てくる固有名詞（顧客・企業・人・案件・アカウント・デモブランド・実在するオブジェクト名など）を、英字とカナの両方で /tmp/coco-quiz-work/extra_denylist.txt に1行1語で書く。クラウドベンダー名・製品名・OSS 名は書かない。該当がなければ空ファイルにする。

5. QUIZ_RULES.md に従って、その日の問題を /tmp/coco-quiz-work/candidate.json に書く。schema/quiz.schema.json に厳密に従い、id は書かない。

6. 事実確認: すべての問題について、Snowflake は `cortex search docs "<キーワード>"`、他社は `curl -sL --max-time 20 <出典URL>` で裏付けを取る。裏付けが取れない問題は差し替えるか削除する。出典 URL は実際に開けたものだけを残す。

7. 検証して暗号化する
   ```bash
   cd /tmp/coco-quiz
   WM=""; [ -s /tmp/coco-quiz-work/watermark.txt ] && WM="--watermark $(cat /tmp/coco-quiz-work/watermark.txt)"
   python3 tools/publish.py --candidate /tmp/coco-quiz-work/candidate.json \
     --extra-denylist /tmp/coco-quiz-work/extra_denylist.txt --recent /tmp/coco-quiz-work/recent.json \
     --require-denylist $WM
   ```
   - 終了コード 0: 手順8へ進む。
   - 終了コード 2: 出力の errors を読み、指摘された箇所を汎化・修正して candidate.json を直し、再実行する（最大3回）。3回直しても 2 の場合は、同じコマンドに `--drop-invalid` を付けて実行する。
   - 終了コード 3: 問題を追加して再実行する（最大2回）。
   - 終了コード 1 または 4: 修正を試みず、手順9の失敗報告をして終了する。

8. 公開する
   ```bash
   cd /tmp/coco-quiz
   git add docs/data
   git status --porcelain
   ```
   docs/data/ 以外の変更が表示されたら、それらはコミットしない（git checkout で戻す）。
   ```bash
   git commit -m "quiz: $(TZ=Asia/Tokyo date +%F) (<N> questions)"
   git push origin main
   ```
   push が拒否されたら `git pull --rebase origin main` のあと、もう一度だけ push する。最後に `git ls-remote origin refs/heads/main` の SHA と `git rev-parse HEAD` が一致することを確認する。

9. 報告する。gather_email_content を呼んで、日本語で次のレポートを送る。問題文・選択肢・機密情報は書かない。
   - 件名: 「CoCo 復習クイズ <DATE>: <N>問を公開」（失敗時は「CoCo 復習クイズ <DATE>: 生成に失敗」）
   - 公開 URL
   - カテゴリ別・出題元別の問題数（publish.py の by_category / by_origin）
   - 履歴: 使用したスレッド数 / 一覧のスレッド数 / 取得できなかった日
   - 更新情報: ソースごとの件数と、失敗したソース
   - 除外した問題: dropped_invalid と dropped_duplicates の件数
   - 今日のふりかえり（candidate.json の summary。匿名化済みのもの）
   - 失敗した場合は、失敗した手順と理由

   レポートを送ったあと、最後の行に次のどちらか1行だけを出力する:
   COCO_QUIZ_DAILY_OK date=<DATE> questions=<N> threads=<使用スレッド数> updates=<更新情報の合計件数>
   COCO_QUIZ_DAILY_FAILED:<1行の理由>
