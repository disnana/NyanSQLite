---
layout: home

hero:
  name: "NyanSQLite"
  text: "Pydanticネイティブ SQLiteラッパー"
  tagline: "Pydantic モデルを登録して、必要な行と列を SQLite から読み取れます。"
  image:
    src: /logo.svg
    alt: NyanSQLite Logo
  actions:
    - theme: brand
      text: 今すぐ始める
      link: /guide
    - theme: alt
      text: 変更履歴
      link: /changelog
    - theme: alt
      text: GitHub
      link: https://github.com/disnana/NyanSQLite

features:
  - title: "モデルを登録"
    details: "型ヒントを使ってテーブルを作り、登録時に既存のスキーマと照合します。"
    link: /guide
  - title: "一覧・集計とページ送り"
    details: "一覧用モデルを検証し、合計を SQL で計算して、同じ時刻の行も順に表示します。"
    link: /read_options
  - title: "大量の行を読む"
    details: "整数主キーの順に、検証済みのモデルや指定列の辞書を 1 件ずつ読み取れます。"
    link: /streaming
  - title: "RC3 の主キー取得・受付制限・容量確認"
    details: "大量の ID を入力順に処理し、受付待ちとロック待ちを調整して、移行前に空き容量を確認できます。"
    link: /scale_options
  - title: "絞り込みと全文検索"
    details: "フィールドの条件や FTS5 を使って検索できます。必要な列だけを辞書で取得することもできます。"
    link: /tutorial
  - title: "非同期処理"
    details: "NyanSQLiteAIO で読み書きとストリーム処理を行えます。"
    link: /async
  - title: "トランザクション"
    details: "複数の変更をまとめて確定し、途中で失敗したときはロールバックできます。"
    link: /transactions
  - title: "スキーマ変更"
    details: "列の変更や削除で読み書きに失敗したときの確認手順を紹介します。"
    link: /error_handling
---
