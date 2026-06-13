# Infisical による秘密情報管理

このリポジトリの環境変数は [Infisical](https://infisical.com) で一元管理しています。
ローカルの `.env*` ファイルはコミットせず、Infisical から注入します。

## セットアップ

```bash
# 1. Infisical CLI をインストール (未導入の場合)
brew install infisical/get-cli/infisical

# 2. ログイン (組織: MEZAME AI / Infisical Cloud US)
infisical login

# 3. このプロジェクトにリンク済み (.infisical.json)。確認:
infisical secrets --env=dev
```

## 使い方

アプリ起動時に環境変数を注入します:

```bash
infisical run --env=dev -- <起動コマンド>     # 例: infisical run --env=dev -- npm run dev
```

`.infisical.json` の `gitBranchToEnvironmentMapping` により、ブランチに応じて環境が自動選択されます。

## 環境一覧

- `dev`

- Workspace ID: `9118151d-1060-43db-97dd-7078e8192d5d`

## 秘密の追加・更新

```bash
infisical secrets set KEY=value --env=dev
```

GUI: https://app.infisical.com から MEZAME AI 組織 → 本プロジェクトで編集できます。
