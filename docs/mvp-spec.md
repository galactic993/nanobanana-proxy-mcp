# FastMCP ベース Nano Banana Proxy MCP MVP仕様書

## 概要

- 新規の Python サービスとして `FastMCP` を使った remote MCP server を構築し、Cloud Run 上で公開 HTTPS endpoint として稼働させる。
- 公式の外部公開面は streamable HTTP の MCP endpoint とし、Claude Cowork / Claude Desktop の remote connector から接続させる。
- 対象範囲は `text-to-image` のみ、1リクエスト1画像、画像編集なし、課金なし、ギャラリーなし。
- MCP サーバーへの認証は OAuth 2.1 で実装し、Nano Banana 用の Gemini API Key は MCP ツール引数やチャットでは受け取らず、外部の安全な設定ページで登録させる。
- 登録済み Gemini API Key は、OAuth 認証で特定した MCP ユーザー ID に紐づけてサーバー側で暗号化保管し、画像生成時にのみ復号して上流 Gemini API 呼び出しへ利用する。
- MVP は `signed_url` 返却を固定とし、`inline_base64` は公開 MCP ではサポートしない。`inline_base64` が必要な検証は内部専用 debug REST に限定する。
- `request_id` はサーバー生成のトレース ID としてのみ扱い、idempotency key には使わない。重複送信抑止は v2 で `Idempotency-Key` 導入時に扱う。

## 公開インターフェース

- MCP サーバー名は `nanobanana-proxy` とする。
- 提供ツールは `generate_image` の1本に絞る。
- `generate_image` の入力は以下とする。
  - `prompt: string` 必須
  - `model?: string` 既定値 `gemini-2.5-flash-image`
  - `aspect_ratio?: string`
  - `image_size?: string`
- `request_id` と `response_mode` はツール入力に含めない。
- モデル allowlist はサーバー定数で管理し、初期値は以下とする。
  - `gemini-2.5-flash-image`
  - `gemini-3.1-flash-image-preview`
  - `gemini-3-pro-image-preview`
- capability matrix は以下を正とする。

| model | aspect_ratio | image_size |
|---|---|---|
| `gemini-2.5-flash-image` | 許可 | 不許可 |
| `gemini-3.1-flash-image-preview` | 許可 | 許可 |
| `gemini-3-pro-image-preview` | 許可 | 許可 |

- `aspect_ratio` の許容値は Gemini API の `ImageConfig.aspectRatio` に合わせて以下に固定する。
  - `1:1`
  - `1:4`
  - `4:1`
  - `1:8`
  - `8:1`
  - `2:3`
  - `3:2`
  - `3:4`
  - `4:3`
  - `4:5`
  - `5:4`
  - `9:16`
  - `16:9`
  - `21:9`
- `image_size` の許容値は Gemini API の `ImageConfig.imageSize` に合わせて以下に固定する。
  - `512`
  - `1K`
  - `2K`
  - `4K`
- ただし MVP では上流挙動の安定性を優先し、既定値は `1K` とする。`2K` と `4K` は preview 系モデルでのみ許可し、feature flag `ENABLE_HIGH_RES_IMAGE_SIZE` が `true` のときだけ開放する。

- JSON Schema 上で条件依存を表現しきれないため、`model` と `image_size` の組み合わせ不正はサーバー側 validator で `400 INVALID_ARGUMENT` に落とす。
- `api_key` は MCP ツール入力に含めない。MCP form elicitation でも受け付けない。
- ユーザーに Gemini API Key が未登録、無効、削除済み、復号失敗、または上流 `401/403` でキー起因と判定された場合、`generate_image` は `409 CREDENTIAL_SETUP_REQUIRED` と URL mode elicitation を返し、`/connect/nanobanana` に誘導する。
- 接続ページでは HTTPS のみを許可し、ログイン済み MCP ユーザー本人であることを確認した上で Gemini API Key を登録する。
- MCP の成功応答は、`structuredContent` と視覚表示用コンテンツを両方返す。
  - `structuredContent`: `request_id`, `status`, `model`, `mime_type`, `width?`, `height?`, `image_url`, `expires_at`, `upstream_request_id?`
  - `content`: FastMCP の resource/link 表現を使った画像参照要素を返す。MVP では Claude Cowork / Claude Desktop で確認済みの FastMCP 現行互換形式に固定し、独自 MIME 拡張は行わない
- 失敗時はツール結果 `isError: true` を返し、`structuredContent` に `request_id`, `status`, `error.code`, `error.http_status`, `error.message` を含める。
- 認証失敗と `images.generate` scope 不足は transport / JSON-RPC レイヤーで失敗させ、業務エラーと上流エラーは tool result として返す。
- `403 FORBIDDEN` は業務上の拒否に限定する。
  - 例: allowlist 外モデル、debug REST の内部ネットワーク外アクセス、無効化された preview モデル指定
  - `/connect/*` で `credentials.manage` scope が不足する場合は transport / HTTP レイヤーで `403` を返し、tool result にはしない
- 上流 Gemini の `403` はクライアント向けには正規化して返し、生の上流 status は `upstream_status` としてログとメトリクスにのみ残す。
- エラー分類は以下に固定する。
  - `400 INVALID_ARGUMENT`
  - `401 UNAUTHENTICATED`
  - `403 FORBIDDEN`
  - `409 CREDENTIAL_SETUP_REQUIRED`
  - `413 PAYLOAD_TOO_LARGE`
  - `422 POLICY_REJECTED`
  - `429 RATE_LIMITED`
  - `500 INTERNAL_ERROR`
  - `502 UPSTREAM_ERROR`
  - `503 SERVICE_UNAVAILABLE`
  - `504 UPSTREAM_TIMEOUT`

## 認証・認可・資格情報設計

- Claude Cowork / Claude Desktop と remote MCP server の認証は OAuth 2.1 で行う。
- OAuth issuer allowlist は MVP では WorkOS 本番 issuer と staging issuer の2系統に固定し、設定値で明示管理する。
- resource indicator / `aud` は `https://<service-domain>/mcp` に固定する。
- FastMCP 側で少なくとも以下を検証する。
  - `iss` が許可 issuer 一覧に含まれること
  - `aud` が当該 MCP resource indicator と一致すること
  - `alg` が許可済み署名方式であること
  - `exp`, `nbf` を検証すること
  - clock skew は前後 60 秒まで許容すること
  - JWKS をキャッシュし、鍵ローテーション時に自動更新できること
- scope は最低でも以下に分離する。
  - `images.generate`: 画像生成ツール実行用
  - `credentials.manage`: 接続ページ操作用
  - `debug.images.generate`: debug REST 用
- `images.generate` のみでは接続ページでのキー登録・更新・削除を許可しない。
- Claude Desktop / Cowork 両対応のため、以下を要件に含める。
  - Dynamic Client Registration
  - Protected Resource Metadata discovery
  - resource indicators
  - redirect URI allowlist
- Gemini API Key は第三者資格情報として扱い、MCP client を経由させない。
- Gemini API Key の登録は URL mode elicitation で外部設定ページへ遷移させ、そのページでのみ入力を受け付ける。
- 設定ページの URL には `elicitationId` など一時トークンを含め、表示時に以下を検証する。
  - リクエスト元ユーザーが MCP の OAuth セッション上の本人であること
  - `elicitationId` が未使用かつ期限内であること
  - 接続操作対象の MCP ユーザー ID と現在のログインユーザーが一致すること
  - CSRF トークンが正しいこと
  - step-up 認証が必要なら通過していること
- セキュリティヘッダーは少なくとも以下を固定する。
  - `Strict-Transport-Security`
  - `Referrer-Policy: no-referrer`
  - `Content-Security-Policy: frame-ancestors 'none'`
  - Cookie は `Secure`, `HttpOnly`, `SameSite=Strict`
- Gemini API Key の保存は Cloud KMS を使ったエンベロープ暗号化とする。
- DEK はユーザー単位で生成する。MVP で全体共有 DEK は採用しない。
- AAD は `user_id + key_version` を含め、DB 行すり替え時に復号不能とする。
- KEK は年次ローテーションを前提にし、再暗号化ジョブを持つ。
- KEK ローテーション時は dual-read ではなく `active_key_version` を保存して単一復号し、バックグラウンド再暗号化ジョブ完了後に旧 KEK を disable する。
- アプリケーション内では平文キーを `SecretStr` 相当のラッパーで扱い、文字列としてログ出力させない。
- MCP の OAuth トークンや ID トークンを Gemini へそのまま転送しない。
- 接続ページには少なくとも以下の管理機能を持たせる。
  - 接続状態の確認
  - Gemini API Key の登録
  - 接続テスト
  - キーの更新
  - キーの削除
- 退会または接続削除時のデータ削除 SLA は30日以内とする。

## 配備・ネットワーク・データ境界

- FastMCP を HTTP transport で起動し、Cloud Run の公開 HTTPS に載せる。
- HTTPS Load Balancer を前段に必須配置し、Cloud Armor をそこで必須適用する。Cloud Run は `internal-and-cloud-load-balancing` を指定する。
- `*.run.app` 直アクセスで allowlist を迂回できない構成にする。
- TLS 1.2 以上を必須にする。
- `X-Forwarded-For` は HTTPS LB から付与されたもののみ信頼する。
- Secret 管理は Secret Manager を使い、少なくとも WorkOS client secret、KMS key resource ID、署名URL発行用 service account 名を格納する。
- JWKS キャッシュ TTL は 10 分、起動時プリフェッチあり、`kid` miss 時は即時再取得する。
- MCP endpoint に加えて以下の HTTP ルートを持つ。
  - `/healthz`
  - `/readyz`
  - `/metrics`
  - `/connect/nanobanana`
  - `/connect/nanobanana/status`
  - `/connect/nanobanana/callback`
  - `POST /v1/images/generate` は `ENABLE_DEBUG_HTTP_API=true` のときだけ有効化する
- `/connect/nanobanana/callback` は接続ページの POST 完了後に遷移する固定完了ルートとし、追加の認証処理は持たない。成功画面またはエラー画面の表示専用とする。
- `/connect/nanobanana/status` は `credentials.manage` scope 必須の GET エンドポイントとし、返却値は `{"status":"not_configured"|"configured"|"invalid"|"expired"}` のみとする。
- `/connect/nanobanana/status` は `updated_at` や理由詳細を返さず、ポーリングは 3 秒間隔、最大 20 回までをクライアント推奨値とする。
- `/connect/nanobanana/status` のレート制限は `user_id` 単位で 20 req/min とする。
- `/readyz` は shallow check ではなく deep readiness とし、Firestore 到達性、KMS 利用可否、GCS signer 利用可否、JWKS キャッシュ初期化可否を確認する。
- debug REST は以下を満たす。
  - internal ingress のみ
  - `debug.images.generate` scope 必須
  - 起動時ログで enabled / disabled を明示
  - 本番 Dockerfile と本番環境変数では既定 `false`
- elicitation の一時ストアは in-memory を禁止し、Firestore Native か Cloud SQL を使う。
- MVP の既定は Firestore Native とする。
- elicitation レコードは以下を保持する。
  - `elicitation_id_hash`
  - `user_id`
  - `created_at`
  - `expires_at`
  - `status`
- `elicitationId` は 256bit CSPRNG で生成し、DB には SHA-256 ハッシュのみ保存する。
- `elicitationId` は URL クエリに平文で載せず、URL fragment に載せてブラウザ初期化後に POST 交換する。
- `elicitationId` の TTL は5分、使用済みまたは期限切れは再利用不可とする。
- `user_id_hash` は `SHA-256(user_id + tenant_hash_salt)` の16進表現とし、`tenant_hash_salt` は Secret Manager で管理する。
- テナント分離は以下の三層で統一する。
  - DB 行は `user_id` 単位
  - GCS オブジェクトキーは `user_id_hash/yyyyMMdd/request_id.png`
  - KMS AAD は `user_id + key_version`
- GCS バケットは uniform access を有効化し、CMEK を使う。
- signed URL は V4 署名とし、サービスアカウント impersonation で発行する。
- signed URL の TTL は既定10分、最大1時間まで内部設定で延長可能とする。
- 1時間 TTL を使うのは運用者向けの一時延長に限定し、通常リクエストでは 10 分固定とする。
- GCS 一時オブジェクトの lifecycle 削除は 24 時間で固定し、signed URL の失効後も短時間残る可能性はあるが再取得不能とする。

## 実装方針

- 入力検証は Pydantic ベースで実装し、モデル allowlist、prompt 長、aspect ratio、image size の整合をここで落とす。
- prompt 長上限は MVP では 8,192 Unicode 文字とし、token 数ではなく文字数基準で判定する。根拠は LLM 互換 UX と簡易実装を優先するためで、tokenizer ベース制御は v2 に送る。
- 禁止語・高リスク入力の入口スキャンを行い、サーバーポリシー違反は `422 POLICY_REJECTED` とする。
- 禁止語辞書はアプリ内の静的設定として Git 管理し、日本語・英語の最小セットから開始する。
- 緊急ブロック追加は設定ファイル更新と再デプロイで反映する。ランタイム動的更新は MVP 対象外とする。
- Gemini 側 safety 設定は最低限のブロックポリシーを明示し、NSFW / 違法生成の拒否方針を持つ。一次判定はアプリ側禁止語、最終判定は Gemini safety に委譲する。
- Gemini 上流は REST の `v1beta/models/{model}:generateContent` を `httpx` で呼び、`x-goog-api-key` を付与する。
- 上流 payload は `contents.parts[].text`、`responseModalities=["IMAGE"]`、必要時のみ `generationConfig.imageConfig.aspectRatio` と `imageSize` を載せる。
- 上流リトライは以下に固定する。
  - 対象: `429`, `500`, `502`, `503`, `504`
  - 初期待機: 250ms
  - backoff factor: 2
  - jitter: full jitter
  - per-attempt timeout: 30秒
  - overall deadline: 60秒
  - 最大再試行回数: 2回
- `504 UPSTREAM_TIMEOUT` は overall deadline 超過または上流タイムアウト時に返し、ローカルの過負荷や依存障害でまだ上流未到達の場合は `503 SERVICE_UNAVAILABLE` とする。
- 生成画像は一時 GCS バケットに保存し、署名付きURLを返す。
- GCS put 失敗時は `500 INTERNAL_ERROR` とし、部分生成物があれば削除を試みる。
- 上流 `401/403` のうち `API key not valid`, `permission denied`, `API_KEY_INVALID`, `API key expired` に相当する Gemini エラーだけを資格情報起因として扱い、`409 CREDENTIAL_SETUP_REQUIRED` に正規化する。それ以外の `403` は `502 UPSTREAM_ERROR` とする。
- この判定に使う Gemini エラーコード / メッセージ一覧は定数化し、上流仕様変更時はこの一覧更新を伴う運用とする。
- 構造化ログには少なくとも以下を残す。
  - `timestamp`
  - `request_id`
  - `user_id`
  - `model`
  - `latency_ms`
  - `upstream_latency_ms`
  - `retry_count`
  - `result`
  - `error_class`
  - `upstream_status`
  - `upstream_request_id`
  - `image_bytes`
  - `gcs_object`
  - `elicitation_id_hash`
- `image_bytes` は画像データ本体ではなく、保存対象画像のバイト長を表す整数値とする。
- prompt 本文は既定で保存しない。必要時は運用フラグで `SHA-256` ハッシュと先頭 N 文字のみ保存できるようにする。
- ログマスキングはグローバルに適用し、少なくとも `x-goog-api-key`, `Authorization`, `AIza`, `sk-` を正規表現でサニタイズする。
- `httpx` は event hooks で request / response header をサニタイズしてから記録する。
- `SecretStr` から平文を取り出せるのは Gemini 呼び出し直前の 1 箇所に限定し、その値を event hooks や例外整形関数へ渡さない。
- 監査ログは通常アプリログと分離し、認証イベント、キー登録・更新・削除、画像生成成否を別シンクへ送る。
- 監査ログ保持は最低90日とする。
- 監査ログには raw key、AAD 構成要素、`user_id` 平文を出さず、`user_id_hash` を使う。
- 退会削除 SLA は Cloud Scheduler + Cloud Run Job で実行し、Firestore、GCS、暗号化資格情報、アプリ監査ログの削除を順次行う。法令上保持が必要な監査ログは識別子匿名化の上で保持する。
- `generate_image` のレート制限は二層で行う。
  - `user_id` 単位: 6 req/min
  - system 全体: 60 req/min
- 自前レート制限超過は `429 RATE_LIMITED` とし、上流 Gemini quota 超過は同じく `429` を返すが、メトリクス上は `rate_limit_source=internal|upstream` で分離する。
- 同一 prompt の連打による重複生成は MVP では許容する。自動 dedupe や idempotency 制御は v2 に送る。
- Cloud Run ランタイムは以下を既定とする。
  - region: `us-central1`
  - request timeout: 75 秒
  - concurrency: 8
  - min instances: 0
  - max instances: 20
  - CPU allocation: request-based
- Gemini API、Cloud Run、GCS はすべて `us-central1` 系に揃え、データ境界とレイテンシのばらつきを抑える。

## シーケンス

### 初回接続

1. ユーザーが Claude Cowork または Claude Desktop から remote MCP server に OAuth でログインする。
2. ユーザーが `generate_image` を呼ぶ。
3. サーバーは `sub` claim に対応する Gemini API Key が未登録、無効、削除済み、または復号不能であることを検知する。
4. サーバーは `409 CREDENTIAL_SETUP_REQUIRED` と URL mode elicitation を返し、`/connect/nanobanana?elicitationId=...` に誘導する。
5. サーバーは `elicitationId` を URL fragment 付きの接続 URL として返す。
6. ユーザーは接続ページを開き、ページ初期化時に fragment 内 `elicitationId` を POST 交換した後で Gemini API Key を入力する。
7. サーバーは `elicitationId`、OAuth セッション、CSRF、対象ユーザー一致を検証し、Gemini API Key を暗号化保存する。
8. 接続ページは `/connect/nanobanana/callback` に遷移して完了表示を返す。MCP への push は行わない。
9. ユーザーは再度 `generate_image` を実行する。
10. 必要なら `/connect/nanobanana/status` を軽量ポーリングに使う。

### 画像生成

1. ユーザーが `generate_image` を呼ぶ。
2. サーバーは OAuth 認証済みユーザー ID と scope を検証する。
3. サーバーは保存済み Gemini API Key を復号する。
4. サーバーは Gemini API の `generateContent` を呼ぶ。
5. サーバーは返却画像を GCS に保存する。
6. サーバーは `structuredContent` と `resource_link` を含む成功レスポンスを MCP client に返す。

## テスト計画

- OAuth:
  - `iss`, `aud`, `alg`, `exp`, `nbf`, JWKS 更新、clock skew の検証が正しく動作すること
  - `images.generate` と `credentials.manage` の scope 分離が効くこと
  - token 期限切れ中の途中リクエストが正しく失敗すること
  - Dynamic Client Registration, PRM discovery, redirect URI allowlist が Claude Cowork / Desktop で成立すること
  - Cloud Run コールドスタート直後でも JWKS / KMS / Firestore client の lazy init が 1 リクエスト目で破綻しないこと
- Elicitation / 接続:
  - Gemini API Key 未登録時に URL mode elicitation が返ること
  - 上流 `401/403` でキー起因と判定された場合も `409 CREDENTIAL_SETUP_REQUIRED` に集約されること
  - `elicitationId` の期限切れ、再利用、race、不一致ユーザー、CSRF 不正で接続ページが拒否されること
  - elicitation 作成中の token 期限切れ race が安全に失敗すること
  - 接続ページで保存した Gemini API Key が暗号化された状態でのみ保存されること
  - 接続テスト、更新、削除後の状態遷移が正しいこと
  - `/connect/nanobanana/status` が `not_configured`, `configured`, `invalid`, `expired` を正しく返すこと
  - セキュリティヘッダーと Cookie 属性が全ルートで付与されること
- 入力 / ポリシー:
  - 許可外モデル、空 prompt、過大 prompt、禁止語入力、`image_size` 非対応モデルが正しく失敗すること
  - preview モデル廃止時に allowlist 更新で安全に拒否できること
  - capability matrix の全組合せが table-driven テストで検証されること
- 上流 / リトライ:
  - 上流 `429`, `500`, `502`, `503`, `504` のみ再試行すること
  - 上流 `4xx` は即時失敗すること
  - 上流 `504` と接続断、ローカル過負荷の境界分類が正しいこと
  - overall deadline 超過時に `504 UPSTREAM_TIMEOUT` になること
- 生成 / 保存:
  - 成功時に GCS に1オブジェクトだけ保存され、返却された signed URL から取得できること
  - signed URL TTL 切れ直前と期限後の挙動が期待通りであること
  - GCS put 失敗時に `500` となり、クリーンアップが試行されること
- 並行 / ランタイム:
  - 同時並行リクエスト数が Cloud Run concurrency と整合し、user 単位 / system 全体で期待どおり制御されること
  - debug REST が内部 IP レンジ外から拒否されること
- 分離 / 暗号:
  - `user_id` 取り違え時に KMS AAD により復号失敗すること
  - KMS ローテーション中と再暗号化後も既存ユーザーが継続利用できること
  - Cloud KMS 権限剥奪時に適切なエラー分類となること
  - DB 行、GCS プレフィックス、KMS AAD の三層でユーザー分離が保たれること
- ログ / 監査:
  - ログ、例外、トレースに raw API Key が一切出ないこと
  - `request_id` がレスポンス、ログ、メトリクスで一貫すること
  - 認証イベント、キー登録・更新・削除、画像生成成否が監査ログへ出ること
  - Firestore TTL 失効と status polling の race で不整合が出ないこと
- debug REST:
  - `ENABLE_DEBUG_HTTP_API=false` で露出しないこと
  - 有効時でも internal ingress と `debug.images.generate` scope が必須であること

## 前提と既定値

- このプロジェクトは現時点で空ディレクトリのため、既存実装への互換は考慮不要とする。
- 実装言語は Python、フレームワークは FastMCP を採用し、NestJS は使わない。
- MVP〜v1 は text-to-image のみで、画像編集は v2 へ送る。
- Gemini API Key はユーザー単位でサーバー保管し、MCP ツール引数やチャットでは受け取らない。
- Gemini API Key の保存は KMS 前提の暗号化保管とし、平文の永続保存は禁止する。
- preview モデルは本番 allowlist に含めるが、既定モデルは `gemini-2.5-flash-image` のままとする。
- 1リクエスト1画像固定とし、複数枚生成は後続フェーズに送る。
- `request_id` はサーバー生成のトレース専用 ID とし、クライアント入力は受け付けない。
